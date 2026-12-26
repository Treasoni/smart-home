import type { Edge } from './plan'
import { finishColor, tileLayout, type Finish } from './surfaces'
import { patternImage } from './surfacePatterns'

// Plan and drag preview use the same pattern, in cm. Anchor each wall at
// its own starting vertex before applying offsets along/across that edge.
export function surfacePaint(id: string, finish: Finish, image?: HTMLImageElement, edge?: Edge) {
  const color = finishColor(finish)
  const src = image?.src ?? patternImage(finish.material)
  if (!src) return { paint: color }
  const { width, height, rotation, offsetX, offsetY, mirrorX, mirrorY } =
    tileLayout(finish, image ? image.naturalHeight / image.naturalWidth : 1)
  const origin = edge ? `translate(${edge.a.x} ${edge.a.y}) rotate(${
    Math.atan2(edge.b.y - edge.a.y, edge.b.x - edge.a.x) * 180 / Math.PI}) ` : ''
  const w = mirrorX ? 2 * width : width, h = mirrorY ? 2 * height : height
  const tile = id + '-tile'
  return { paint: 'url(#' + id + ')', definition: <defs>
    <pattern id={id} width={w} height={h} patternUnits="userSpaceOnUse"
      patternTransform={origin + `translate(${offsetX} ${offsetY}) rotate(${rotation})`}>
      <rect width={w} height={h} fill={color} />
      <g style={{ mixBlendMode: 'multiply' }}>
        <image id={tile} href={src} width={width} height={height} preserveAspectRatio="none" />
        {mirrorX && <use href={'#' + tile} transform={`translate(${w} 0) scale(-1 1)`} />}
        {mirrorY && <use href={'#' + tile} transform={`translate(0 ${h}) scale(1 -1)`} />}
        {mirrorX && mirrorY && <use href={'#' + tile} transform={`translate(${w} ${h}) scale(-1 -1)`} />}
      </g>
    </pattern>
  </defs> }
}
