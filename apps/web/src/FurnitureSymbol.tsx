import { useId } from 'react'
import { appearance, preset, itemSize, type Material } from './furniture'
import type { Item } from './plan'

// Vector textures stay legible at editing zoom and work without a GPU.
function Finish({ id, material, color }: { id: string; material: Material; color: string }) {
  if (material === 'metal') return <linearGradient id={id} x2=".8" y2=".4">
    {[0, .35, .53, .72, 1].map((offset, i) => <stop key={offset} offset={offset}
      stopColor={[`color-mix(in srgb, ${color}, black 25%)`, color, `color-mix(in srgb, ${color}, white 42%)`, color, `color-mix(in srgb, ${color}, black 20%)`][i]} />)}
  </linearGradient>
  const size = { wood: 32, stone: 36, fabric: 7, leather: 12, matte: 12 }[material]
  return <pattern id={id} patternUnits="userSpaceOnUse" width={size} height={size} stroke="none">
    <rect width={size} height={size} fill={color} />
    <g fill="none" stroke="#372819" strokeOpacity=".15" strokeWidth="1">
      {material === 'wood' && <>
        <path d="M0 5Q6 5 13 8T32 5M0 16C8 16 8 12 16 12S25 16 32 16M0 23Q10 20 17 23T32 23" />
        <path stroke="#fff" strokeOpacity=".33" d="M0 27C8 27 18 31 32 27M12 16Q15 14 20 16" />
      </>}
      {material === 'fabric' && <path d="M2 0V7M5 0V7M0 3H7M0 6H7" />}
      {material === 'leather' && <path d="M2 6l2-1 2 3m2-6 2 1M7 10l3-2" />}
      {material === 'stone' && <>
        <path d="M0 28L9 23 14 16 22 14 36 3M14 16L12 7 7 0" />
        <path d="M0 29L10 24 15 17 22 15 36 4" stroke="white" strokeOpacity=".6" />
      </>}
    </g>
  </pattern>
}

export function FurnitureSymbol({ item }: { item: Item }) {
  const id = useId()
  const { width, depth } = itemSize(item)
  const base = preset(item)
  const { color, material } = appearance(item)
  const legacy = !item.color && !item.material
  const finish = `url(#${id})`
  return <g transform={`scale(${width / base.width} ${depth / base.depth})`} className="fp-symbol"
    data-material={material} data-color={color}>
    <defs><Finish id={id} material={material} color={color} /></defs>
    <Shape item={item} fill={finish} legacy={legacy} />
  </g>
}

function Shape({ item, fill, legacy }: { item: Item; fill: string; legacy: boolean }) {
  const { width: w, depth: d } = preset(item)
  const top = (radius = 3) =>
    <rect x={-w / 2} y={-d / 2} width={w} height={d} rx={radius} fill={fill} />
  const accent = '#f8eddc'
  switch (item.kind) {
    case 'custom': {
      const { width, depth } = itemSize(item)
      const edge = Math.min(width, depth)
      return <>
        {top(6)}
        <path d="M0 -24 22 -12V12L0 24 -22 12V-12ZM-22 -12 0 0 22 -12M0 0V24"
          transform={`scale(${edge / width} ${edge / depth})`}
          fill="white" fillOpacity=".28" strokeWidth="3" strokeLinejoin="round" />
      </>
    }
    case 'sofa': return <>
      <rect x="-100" y="-42.5" width="200" height="85" rx="10" fill={legacy ? '#b4bfad' : fill} />
      {[-82, 1].map(x => <rect key={x} x={x} y="-24" width="81" height="65" rx="7"
        fill={legacy ? '#d2d9c8' : 'white'} fillOpacity={legacy ? 1 : .22} />)}
      <path d="M-83 31V-24H83V31" fill="none" />
    </>
    case 'armchair': return <>
      {top(14)}
      <rect x="-30" y="-24" width="60" height="63" rx="8" fill="white" fillOpacity=".19" />
      <path d="M-33 -28Q0 -35 33 -28" fill="none" />
    </>
    case 'bed':
    case 'single_bed': return <>
      <rect x={-w / 2} y="-100" width={w} height="200" rx="5" fill="#eee6da" />
      {(item.kind === 'bed' ? [-70, 5] : [-32.5]).map(x =>
        <rect key={x} x={x} y="-90" width="65" height="39" rx="6" fill="#fff" />)}
      <rect x={-w / 2} y="-39" width={w} height="139" rx="5" fill={legacy && item.kind === 'bed' ? '#ccd4dc' : fill} />
      <path d={`M${-w / 2} -15h${w}`} />
    </>
    case 'table': return <>
      <rect x="-60" y="-37.5" width="120" height="75" rx="11" fill={legacy ? '#d9ad80' : fill} />
      <rect x="-50" y="-27.5" width="100" height="55" rx="6" fill="none" opacity=".5" />
    </>
    case 'coffee_table': return <>
      <ellipse rx="50" ry="27.5" fill={fill} />
      <rect x="-32" y="-15" width="21" height="27" rx="2" fill={accent} transform="rotate(-12)" />
      <circle cx="23" cy="4" r="8" fill="#f5e9d6" />
    </>
    case 'bench': return <>
      {top(5)}
      <path d="M-59 0H59M-45 -20V20M45 -20V20" fill="none" opacity=".6" />
    </>
    case 'chair': return <>
      {top(7)}
      <rect x="-23" y="-26" width="46" height="7" rx="3" fill="#906746" />
    </>
    case 'desk': return <>
      {top()}
      <rect x="-37" y="-23" width="46" height="30" rx="2" fill="#eeeae0" />
      <path d="M-35 -16H7M-32 -10H3M-32 -4H3" opacity=".5" />
      <rect x="28" y="-18" width="25" height="32" rx="2" fill="#7f9990" />
    </>
    case 'wardrobe': case 'dresser': case 'nightstand': case 'tv_console': case 'bookcase': {
      const n = { wardrobe: 3, dresser: 2, nightstand: 1, tv_console: 3, bookcase: 2 }[item.kind]
      return <>
        {top()}
        {Array.from({ length: n }, (_, i) => <g key={i} transform={`translate(${-w / 2 + i * w / n} ${d / 2})`}>
          <rect x="0" y="-8" width={w / n} height="8" rx="2" fill="#523b22" fillOpacity=".17" />
          <path d={`M${w / n / 2 - 5} -4h10`} stroke={accent} />
        </g>)}
        {item.kind === 'bookcase' && <path d="M-30 -16V9M-22 -16V9M-15 -16V9M-8 -16L0 9M28 -16V9" opacity=".6" />}
        {item.kind === 'tv_console' && <rect x="-50" y="-13" width="100" height="6" rx="2" fill="#514a45" />}
      </>
    }
    case 'ottoman': return <>
      <circle r="27" fill={fill} />
      <circle r="21" fill="none" strokeDasharray="3 2" />
    </>
    case 'lamp': return <>
      <circle r="20" fill={legacy ? item.binding_id ? '#ffce7a' : '#ffedc1' : fill} />
      <circle r="8" fill={item.binding_id ? '#ffce7a' : '#fff9e9'} />
    </>
  }
}
