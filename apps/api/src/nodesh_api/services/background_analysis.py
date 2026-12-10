"""Compute analysis outside the write transaction and publish one verified revision."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
from pathlib import Path
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from nodesh_api.models.analysis import AnalysisRun, DocumentAnalysisCache
from nodesh_api.models.document import Document
from nodesh_api.models.workspace import Workspace
from nodesh_api.services.analysis_queue import (
    ENGINE_VERSION, PARSER_VERSION, Claim, belongs_to_current_workspace, handle_run_failure, owned_run, renew_claim,
)
from nodesh_api.services.concept_extraction import ConceptProfile, build_concept_profile
from nodesh_api.services.concepts import ConceptPlan, apply_concept_plan, concept_text, load_concept_inputs, plan_concepts
from nodesh_api.services.documents import (
    AnalysisSource, load_analysis_sources, make_document_passages, parse_legacy_source, store_document_extraction,
)
from nodesh_api.services.relationships import (
    DocumentObservations, PlannedRelationship, apply_relationship_plan, observe_document_relationships, plan_relationships,
)
from nodesh_api.services.search import PreparedSearchIndex, prepare_search_index
from nodesh_api.services.senses import SenseScope, load_sense_scope
from nodesh_api.services.upload_changes import describe_upload, snapshot_upload
from nodesh_api.services.workspaces import advance_workspace_revision, get_active_workspace, lock_active_workspace

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AnalysisInputs:
    sources: list[AnalysisSource]
    identities: dict[str, UUID]
    aliases: dict[str, str]
    cache: dict[UUID, DocumentAnalysisCache]
    limit: int
    senses: SenseScope


@dataclass(frozen=True)
class StagedAnalysis:
    sources: list[AnalysisSource]
    concepts: ConceptPlan
    relationships: list[PlannedRelationship]
    cache_updates: dict[UUID, dict]
    search_indexes: dict[UUID, PreparedSearchIndex]


def load_inputs(session: Session, claim: Claim) -> AnalysisInputs | None:
    now = datetime.now(timezone.utc)
    run = session.scalar(select(AnalysisRun).where(owned_run(claim, now), belongs_to_current_workspace(now)))
    if run is None:
        return None
    sources = load_analysis_sources(session, claim.workspace_id)
    identities, aliases = load_concept_inputs(session, claim.workspace_id)
    cached = session.scalars(select(DocumentAnalysisCache).where(
        DocumentAnalysisCache.document_id.in_([source.document.id for source in sources]),
        DocumentAnalysisCache.engine_version == ENGINE_VERSION, DocumentAnalysisCache.parser_version == PARSER_VERSION,
    ))
    return AnalysisInputs(sources, identities, aliases, {row.document_id: row for row in cached}, run.concept_limit,
                          load_sense_scope(session, claim.workspace_id))


def prepare_analysis(
    workspace_id: UUID, inputs: AnalysisInputs, uploads_directory: Path, continue_run: Callable[[str], bool],
) -> StagedAnalysis | None:
    sources = []
    profiles = {}
    profile_updates = {}
    valid_cache = {}
    search_indexes = {}
    for source in inputs.sources:
        document_id = source.document.id
        if not inputs.senses.by_document.get(document_id) and (parsed := parse_legacy_source(source.document, uploads_directory)) is not None:
            if not continue_run("preparing"):
                return None
            passages = make_document_passages(document_id, parsed)
            source = AnalysisSource(source.document, passages, parsed)
            search_indexes[document_id] = prepare_search_index(document_id, parsed.text, passages)
        sources.append(source)
        cached = inputs.cache.get(document_id)
        if cached is not None and cached.content_revision == source.content_revision and source.parsed is None:
            profiles[document_id] = ConceptProfile.from_cache(cached.profile)
            valid_cache[document_id] = cached
        else:
            profile = profiles[document_id] = build_concept_profile(concept_text(source))
            profile_updates[document_id] = asdict(profile)

    if not continue_run("ranking"):
        return None
    concepts = plan_concepts(workspace_id, sources, inputs.identities, inputs.aliases, limit=inputs.limit,
                             profiles=profiles, senses=inputs.senses)

    observations = []
    cache_updates = {}
    for source in sources:
        document_id = source.document.id
        links = concepts.links[document_id]
        signature = sorted((str(link.concept_id), concepts.names[link.concept_id], link.occurrence_count, link.aliases)
                           for link in links)
        assignments = inputs.senses.by_document.get(document_id, [])
        scope_key = sorted((str(item.passage_id), str(item.source_id), str(item.sense_id)) for item in assignments)
        key = sha256(json.dumps([signature, scope_key]).encode()).hexdigest()
        cached = valid_cache.get(document_id)
        if cached is not None and cached.relationship_key == key and cached.observations is not None:
            observation = DocumentObservations.from_cache(document_id, cached.observations)
        else:
            observation = (observe_document_relationships(source, links, concepts.names, inputs.senses) if assignments
                           else observe_document_relationships(source, links, concepts.names))
            cache_updates[document_id] = {
                "content_revision": source.content_revision, "parser_version": PARSER_VERSION,
                "engine_version": ENGINE_VERSION, "profile": cached.profile if cached is not None else profile_updates[document_id],
                "relationship_key": key, "observations": observation.to_cache(),
            }
        observations.append(observation)
    relationships = plan_relationships(observations)
    return StagedAnalysis(sources, concepts, relationships, cache_updates, search_indexes)


def publish_analysis(session: Session, claim: Claim, analysis: StagedAnalysis) -> bool:
    workspace_id = claim.workspace_id
    if not lock_active_workspace(session, workspace_id):
        return False
    now = datetime.now(timezone.utc)
    run = session.scalar(update(AnalysisRun).where(owned_run(claim, now), belongs_to_current_workspace(now))
                         .values(stage="publishing").returning(AnalysisRun))
    if run is None:
        return False

    uploaded_document_id = run.uploaded_document_id
    before = snapshot_upload(session, workspace_id, uploaded_document_id) if uploaded_document_id is not None else None
    source_changed = False
    for source in analysis.sources:
        if source.parsed is not None:
            document = session.get(Document, source.document.id)
            if document is None or document.content_revision != source.document.content_revision:
                return False
            store_document_extraction(
                session, document, source.parsed, passages=source.passages,
                search_index=analysis.search_indexes[document.id], advance_revision=False,
            )
            source_changed = True
    apply_concept_plan(session, workspace_id, analysis.concepts)
    apply_relationship_plan(session, workspace_id, analysis.relationships)

    for document_id, values in analysis.cache_updates.items():
        cached = session.get(DocumentAnalysisCache, document_id)
        if cached is None:
            session.add(DocumentAnalysisCache(document_id=document_id, **values))
        else:
            for name, value in values.items():
                setattr(cached, name, value)

    if uploaded_document_id is not None and before is not None:
        changes = describe_upload(uploaded_document_id, before, snapshot_upload(session, workspace_id, uploaded_document_id))
        run.upload_changes = changes.model_dump(mode="json")
    if get_active_workspace(session, workspace_id) is None:
        return False
    session.get(Workspace, workspace_id).concept_limit = run.concept_limit
    run.input_revision, run.published_revision = advance_workspace_revision(
        session, workspace_id, input_changed=source_changed, graph_changed=True, publishing_run=run.id,
    )
    run.status = "succeeded"
    run.stage = None
    run.lease_token = None
    run.lease_until = None
    run.finished_at = datetime.now(timezone.utc)
    session.commit()
    return True


def execute_analysis(claim: Claim, session_factory: Callable[[], Session], uploads_directory: Path) -> None:
    def continue_run(stage: str) -> bool:
        with session_factory() as session:
            return renew_claim(session, claim, stage=stage)

    try:
        with session_factory() as session:
            inputs = load_inputs(session, claim)
        if inputs is None:
            return
        analysis = prepare_analysis(claim.workspace_id, inputs, uploads_directory, continue_run)
        if analysis is not None and continue_run("publishing"):
            with session_factory() as session:
                publish_analysis(session, claim, analysis)
    except Exception:
        logger.error("Background analysis attempt failed")
        with session_factory() as session:
            handle_run_failure(session, claim)
