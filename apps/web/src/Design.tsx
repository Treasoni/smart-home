import type { ReactElement } from 'react'
import * as ToggleGroup from '@radix-ui/react-toggle-group'
import * as Tooltip from '@radix-ui/react-tooltip'
import { LayoutGrid, List } from 'lucide-react'

export function applyTheme(dark: boolean) {
  document.documentElement.classList.toggle('dark', dark)
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
}

export function Brand() {
  return <div className="brand"><img width="37" height="37" src="/favicon.svg" alt="" />Smart Home</div>
}

export function Hint({ label, children }: { label: string; children: ReactElement }) {
  return <Tooltip.Root>
    <Tooltip.Trigger asChild>{children}</Tooltip.Trigger>
    <Tooltip.Portal>
      <Tooltip.Content className="hint" sideOffset={7}>
        {label}<Tooltip.Arrow />
      </Tooltip.Content>
    </Tooltip.Portal>
  </Tooltip.Root>
}

export function RoomView({ list, setList }: { list: boolean; setList: (list: boolean) => void }) {
  return <ToggleGroup.Root className="view-toggle" type="single" aria-label="房间视图"
    value={list ? 'list' : 'grid'} onValueChange={value => { if (value) setList(value === 'list') }}>
    <Hint label="网格视图">
      <ToggleGroup.Item className="icon-button" value="grid" aria-label="网格视图"><LayoutGrid /></ToggleGroup.Item>
    </Hint>
    <Hint label="列表视图">
      <ToggleGroup.Item className="icon-button" value="list" aria-label="列表视图"><List /></ToggleGroup.Item>
    </Hint>
  </ToggleGroup.Root>
}
