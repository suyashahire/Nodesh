const graphicStyles = [
  "color", "display", "fill", "fill-opacity", "filter", "font-family", "font-size",
  "font-style", "font-weight", "letter-spacing", "opacity", "paint-order",
  "stroke", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "stroke-opacity",
  "stroke-width", "text-anchor", "visibility",
];

export function serializeGraphSvg(source: SVGSVGElement, width: number, height: number): string {
  const clone = source.cloneNode(true) as SVGSVGElement;
  clone.setAttribute("width", String(width));
  clone.setAttribute("height", String(height));
  const originals = source.querySelectorAll<SVGElement>("*");
  const copies = clone.querySelectorAll<SVGElement>("*");
  originals.forEach((original, index) => {
    const computed = getComputedStyle(original);
    for (const property of graphicStyles) {
      const value = computed.getPropertyValue(property);
      if (value) copies[index].style.setProperty(property, value);
    }
  });
  return new XMLSerializer().serializeToString(clone);
}
