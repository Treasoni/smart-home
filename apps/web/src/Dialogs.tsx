import { RoomDevices } from './RoomDevices'
import { ApiError } from './http'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Check, CircleAlert, Pencil, Trash2, X } from 'lucide-react'
import { accessLabels, allKinds, api, kinds, type Kind, type Room } from './rooms'

export function KindIcon({ kind }: { kind: Kind }) {
  const Icon = kinds[kind].icon
  return <span className="kind-icon" data-kind={kind}><Icon size={25} /></span>
}

export function Modal({ title, close, children, busy }: {
  title: string; close: () => void; children: ReactNode; busy?: boolean
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  // Close before React detaches the node so the browser can restore focus.
  useLayoutEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])
  return <dialog ref={dialog} aria-labelledby="modal-title" onCancel={event => {
    event.preventDefault()
    if (!busy) close()
  }}>
    <div className="modal-head">
      <h2 id="modal-title">{title}</h2>
      <button className="icon-button" aria-label="关闭" onClick={close} disabled={busy}><X /></button>
    </div>
    {children}
  </dialog>
}

export type RoomSelection = { room: Room } | { preset?: Kind }

export function RoomDialog({ selection, close, onSuccess, onError, canEdit, manage }: {
  canEdit: boolean
  manage: () => void
  selection: RoomSelection
  close: () => void
  onSuccess: (message: string, createdId?: string) => void
  onError: (error: unknown) => void
}) {
  const room = 'room' in selection ? selection.room : null
  const preset = 'preset' in selection ? selection.preset : null
  const [mode, setMode] = useState<'detail' | 'form' | 'delete'>(room ? 'detail' : 'form')
  const [name, setName] = useState(room?.name ?? (preset && preset !== 'other' ? kinds[preset].label : ''))
  const [kind, setKind] = useState<Kind>(room?.kind ?? preset ?? 'living')
  const [area, setArea] = useState(room?.area?.toString() ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (mode === 'form') {
      input.current?.focus()
      input.current?.select()
    }
  }, [mode])

  const title = mode === 'detail' ? '房间详情' : mode === 'delete' ? '删除房间' : room ? '编辑房间' : '添加房间'
  function cancel() {
    if (!room || mode === 'detail') return close()
    setError('')
    setName(room.name)
    setArea(room.area?.toString() ?? '')
    setKind(room.kind)
    setMode('detail')
  }

  async function submit() {
    if (busy) return
    const value = name.trim()
    if (!value && mode === 'form') {
      input.current?.focus()
      return setError('请输入房间名称')
    }
    if (mode === 'form' && area && (!/^\d+(\.\d)?$/.test(area) || +area <= 0 || +area > 9999)) {
      return setError('请输入 0 到 9999 之间的正数，最多保留一位小数')
    }
    setBusy(true)
    setError('')
    try {
      if (mode === 'delete' && room) {
        await api.remove(room.id)
        onSuccess('已删除房间')
      } else {
        const data = { name: value, kind, area: area ? +area : null }
        if (room) {
          await api.update(room.id, data)
          onSuccess('已保存修改')
        } else {
          const created = await api.create(data)
          onSuccess('已添加房间', created.id)
        }
      }
    } catch (err) {
      setBusy(false)
      setError((mode === 'delete' ? '删除失败，' : '保存失败，') +
        (err instanceof ApiError ? err.message : '请重试'))
      onError(err)
    }
  }

  return <Modal title={title} close={close} busy={busy}>
    {mode === 'detail' && room ? <>
      <div className="room-title"><KindIcon kind={room.kind} /><strong>{room.name}</strong></div>
      <dl>
        {!canEdit && room.access && <div><dt>我的权限</dt><dd className="access-tag">{accessLabels[room.access]}</dd></div>}
        <div><dt>房间类型</dt><dd>{kinds[room.kind].label}</dd></div>
        <div><dt>面积</dt><dd>{room.area === null ? '未填写' : room.area + ' m²'}</dd></div>
        <div><dt>房间编号</dt><dd className="identifier">{room.id}</dd></div>
      </dl>
      <RoomDevices key={room.id + ':' + room.access} roomId={room.id} control={canEdit || room.access === 'control'}
        manage={canEdit ? manage : undefined} />
      {canEdit && <div className="actions">
        <button className="delete-link" onClick={() => setMode('delete')}><Trash2 />删除房间</button>
        <button className="primary" onClick={() => setMode('form')}><Pencil />编辑房间</button>
      </div>}
    </> : <form onSubmit={e => { e.preventDefault(); void submit() }}>
      {mode === 'delete'
        ? <p className="delete-prompt">确定删除「{room?.name}」吗？删除后将解除房间内的设备绑定并清除成员授权，Home Assistant 中的设备会保留。</p>
        : <>
          <label className="field">房间名称
            <input ref={input} placeholder="例如：主卧" value={name} maxLength={40}
              onChange={e => { setName(e.target.value); setError('') }} disabled={busy} />
          </label>
          <fieldset disabled={busy}>
            <legend>房间类型</legend>
            <div className="options">{allKinds.map(key => {
              const { icon: Icon, label } = kinds[key]
              return <label key={key}>
                <input type="radio" name="kind" checked={kind === key} onChange={() => {
                  if (!room && name === kinds[kind].label) setName(key === 'other' ? '' : label)
                  setKind(key)
                }} />
                <Icon size={23} />{label}
                {kind === key && <Check size={14} />}
              </label>
            })}</div>
          </fieldset>
          <label className="field"><span>面积 <small>选填</small></span>
            <span className="area-input">
              <input inputMode="decimal" placeholder="0.0" value={area} disabled={busy}
                onChange={e => { setArea(e.target.value); setError('') }} />
              <span aria-hidden="true">m²</span>
            </span>
          </label>
        </>}
      {error && <p className="error-text" role="alert"><CircleAlert size={17} />{error}</p>}
      <div className="actions">
        <button type="button" className="secondary" onClick={cancel} disabled={busy}>取消</button>
        <button type="submit" className={mode === 'delete' ? 'danger' : 'primary'} disabled={busy}>
          {busy ? '正在处理…' : mode === 'delete' ? '确认删除' : room ? '保存修改' : '确认添加'}
        </button>
      </div>
    </form>}
  </Modal>
}

export function Help({ close, canEdit, devices, plan, control, cinema }: {
  close: () => void; canEdit: boolean; devices: boolean; plan: boolean; control: boolean; cinema?: boolean
}) {
  if (control) return <Modal title="使用 3D 家庭" close={close}>
    <div className="guide">
      {cinema && <>
        <h3>如何进入家庭影视墙？</h3>
        <p>点顶部的“影视”直接进入片单，无需再输入观看密码。</p>
        {canEdit && <p>首次使用时，点头像进入“影视墙设置”。为家人开通时，点头像 → 成员管理 → 选择成员，勾选“影视访问”并保存。</p>}
      </>}
      <h3>如何查看整层设备？</h3>
      <p>登录后直接显示 3D 户型。点房间拉近查看设备，点空白处退回。多层住宅先显示常用层，选楼层后点星标就能更改。每个浏览器按账号记住常用层。点“全屋”可展开楼层，查看所有已授权的房间，包括还没画进户型的房间。</p>
      <p>点“详细视图”查看房间布局和设备列表。多层住宅可以点“整栋总览”逐层浏览，或点“立体分层”切换实际高度、调整间距和隐藏楼层。点“返回首页”回到全屋。</p>
      <h3>怎么开关灯？</h3>
      <p>首页和沉浸预览里，轻点金色实线圈的灯泡就能开关灯。点房间或虚线灯泡查看设备。拖动旋转，双指缩放。详细视图里点灯泡只选中灯具。</p>
      <p>找不到灯泡？用“快捷灯控”里的开关。手机底部可以左右滑动，横屏平板在右侧上下滚动。模型还在加载时也能操作。</p>
      <p>整机按台统计，拆分的实体按路统计。双路灯两路全开算 2 盏，点对应的开关可以单独控制。快捷灯控只统计你现在能操作的灯。</p>
      <p>“开启中”和“关闭中”表示还在等待回报。看到“状态待确认”时，点“查询状态”向 Home Assistant 核实当前灯态。查询失败时只显示上次状态，系统不会重发指令。</p>
      <h3>室温来自哪里？</h3>
      <p>管理员在房间设备中点“设置室温来源”，选好室内探头后保存。没有指定时按传感器原名显示。指定的探头离线时会提示室温暂不可用。</p>
      {canEdit && <>
        <h3>第一次怎么设置？</h3>
        <p>点“画我家”画整层，或导入 JPG、PNG 作为底图。添加墙线、命名房间，保存后回到 3D 家庭。演示户型只能预览。点顶部“连接手机”可查看当前家庭网址和二维码。</p>
        <h3>怎样给主灯和灯带分别找位置？</h3>
        <p>在“设备中心”连接 Home Assistant。回到“3D 家庭”点“布置设备”，选择天花板、墙面、地面或家具模型，再点实际位置。用名称或实体 ID 搜索，核对房间和状态后点“确认绑定”。主灯和灯带分别操作一次。没有合适的模型时可直接在安装面放标记。</p>
        <p>确认时会将未分配的实体放入所选房间。旧整机需先核对通道再拆分，其他房间的实体需到设备中心移动。布置或编辑时不会控制家电。点“完成布置”后才能操作。</p>
      </>}
      <h3>为什么没有开关？</h3>
      <p>只支持已连接且允许控制的单灯。灯组、传感器、离线设备和只读房间只显示状态。布置在家具上的设备可以从标记或房间列表查看。</p>
    </div>
  </Modal>
  if (plan && canEdit) return <Modal title="户型设计帮助" close={close}>
    <div className="guide">
      <h3>画好后怎么用？</h3>
      <p>第一次画好楼层后，点“保存户型”会回到 3D 家庭。想接着布置可点“保存并继续编辑”。以后保存会留在编辑页，也能点“保存并进入 3D 家庭”查看当前房间。</p>
      <h3>如何编辑多层户型？</h3>
      <p>旧图自动归入 1F。点楼层栏的“＋”创建楼层，地下层使用负标高。切换时保留草稿，点“保存户型”一起保存所有楼层。在房间布局中选择“移动到楼层”，可连同家具、装修和灯具绑定一起移动。删除楼层前需先移空并保存。</p>
      <p>在“参考底图”选择相邻楼层，青色虚线表示只读墙线。绘制或拖动房间时可跨层吸附，按住 Alt 暂停。选中房间后点“对齐房间”，选择参考房间和锚点，预览位移再应用。切层会关闭底图。</p>
      <h3>怎样按自家户型图描墙？</h3>
      <p>点“导入底图”，选 JPG 或 PNG。把两个圆点拖到同一段墙的两端，输入实际长度并选米或毫米。点“应用底图”，按需要调透明度。图片只在当前编辑页使用，离开后需重新导入。</p>
      <h3>如何开始绘制？</h3>
      <p>从“画楼层外轮廓”开始。拖出矩形或输入面宽和进深，也可以点“逐点画外框”，依次点转角，再点起点闭合。点“连续画墙”，点转角继续，拖动可另起一笔。闭合自动分房，未闭合的隔墙也能保存。要按距离分房，用“画隔墙”里的“按尺寸划分”。</p>
      <p>点“结束画墙”，用“整层命名”对照编号填写各区名称，或点区域关联已有房间。点“保存户型”才会创建新房间，并向获授权的家人更新布局。改墙影响设备时请先核对清单，原房间和权限会保留。</p>
      <h3>怎么让两个房间相通？</h3>
      <p>点两室之间的墙，选择“房门”或“开放门洞”，拖动开口可调整位置。“无墙分区”以虚线划分空间，保留各自的房间和设备。选“实墙”会封闭这段墙上的开口。</p>
      <p>拖动共墙会同步改变两边的轮廓。家具保持原位，出现红色冲突标记时，请缩短移动距离或先移动家具。普通家具可横跨虚线，家具中心仍需留在原区域。</p>
      <h3>如何沿用旧户型？</h3>
      <p>打开旧图时会自动识别共墙。点“待确认”核对错开的墙或开口。保存前可以直接退出，保存时系统会保留原图备份。恢复只改变户型，已取消的设备关联不会恢复。</p>
      <h3>如何修改轮廓？</h3>
      <p>拖动房间内部移动整个房间，拖圆点改墙或顶点。矩形可转为异形。选中墙面后可以添加顶点或删除起点，先移除受影响墙段上的门窗。宽度与进深表示整个轮廓的外接尺寸。</p>
      <h3>如何在同一面墙添加多个门窗？</h3>
      <p>选墙后可连续点“门”或“窗”。在图上或列表中选中一个门窗，拖动把手或输入中心到“起”的距离，也可单独移除。与墙端和相邻门窗至少留 10 厘米。</p>
      <h3>如何调整门窗尺寸？</h3>
      <p>拖选中门窗两端的方块对称调宽，方块太近时请放大图纸。也可直接输入宽高，把窗台高度设为 0 就能做落地窗。门顶和窗顶不能超过墙高。窄墙可用“自定义添加”先设置尺寸。</p>
      <h3>如何改变门型和开门方向？</h3>
      <p>单开门可切换铰链位置，双开门分成等宽两扇。选择向内开或向外开时，扇形表示开门 90° 扫过的区域。共墙门只在一侧添加，外开会检查相邻房间的墙、家具和门扇。</p>
      <p>推拉门的两片门板在洞口内沿双轨叠放，按箭头方向向起点或终点收拢，留出一半通行宽度。</p>
      <h3>怎样给房间换颜色或铺贴图？</h3>
      <p>选中房间，点“空间装修”。可设置全部墙面、单面墙、地板或天花板。单面墙的设置会优先使用，点“跟随全部墙面”可取消。编辑天花板时会自动显示半透明顶面，在 3D 视图右上角可以随时开关。</p>
      <p>点“本地贴图”，选择静态 PNG、JPEG 或 WebP 图片，预览后点“导入并使用”。“平铺宽度”是每份图案旋转前的宽度，单位是厘米。用“原色”移除叠色。贴图库立即保存，应用效果需点“保存户型”。</p>
      <h3>如何选择和更换家具？</h3>
      <p>在“模型库”中按类别筛选或搜索名称、用途和房间，点卡片放入当前房间。在平面图、3D 预览或列表中选中家具，点“更换模型”可保留中心、角度和自定义外观，尺寸使用新款默认值。已关联设备的落地灯需要先切换为“仅展示模型”。</p>
      <p>点“导入模型”选择静态 GLB 或 GLTF，分离式文件需同时选中配套的 BIN 和 PNG、JPEG 贴图，合计最多 20 MiB。预览并校准厘米尺寸后保存到“我的模型”。改名、分类和默认尺寸立即保存，不改变现有家具尺寸。删除前请先移除所有引用并保存户型。</p>
      <h3>怎么调整材质和颜色？</h3>
      <p>选中家具后点选材质与颜色，也可点调色盘或填写六位色号，如 #51818C。主体和装饰分开着色。“恢复默认外观”会保留尺寸、位置、角度和灯具关联。无 WebGL 时用明暗近似表现材质。</p>
      <h3>怎样改变家具大小和方向？</h3>
      <p>点选家具，拉角点调宽和深，拖圆形手柄旋转。也可以在下方输入宽、深、高和 0–359° 的整数角度。位置从房间外接框的左上角量到家具中心。小件家具可从列表选中，放大画布后再拖动。</p>
      <h3>如何对齐家具？</h3>
      <p>靠近墙面、房间中心线或另一件家具时，绿色虚线会标出对齐位置。旋转时可对齐墙面、家具或每 15° 的角度。点“吸附”可关闭，按住 Alt 可临时暂停。直接输入数值可精确到 1 厘米和 1°。</p>
      <h3>家具放不下怎么办？</h3>
      <p>家具的矩形占地可以贴边。与其他家具重叠、穿墙或挡住门扇时，本次调整不会生效。旧图有碰撞时，点击“定位冲突”逐一移开或删除，再保存。</p>
      <h3>如何关联灯光？</h3>
      <p>保存后回“3D 家庭”，点“布置设备”选位置和灯光实体。也可选中落地灯，关联房间里的单灯。编辑期间仅预览灯态。</p>
      <h3>保存会改动房间吗？</h3>
      <p>请在离开前保存户型。图上面积单独计算，移出图纸会同时移除图中的家具，原房间和设备绑定保留。只有管理员可访问整套户型。</p>
    </div>
  </Modal>
  if (canEdit && devices) return <Modal title="设备中心帮助" close={close}>
    <div className="guide">
      <h3>怎样按品牌添加设备？</h3>
      <p>先在清单里找已有设备。还没接入时，打开“品牌目录”选择型号对应的方式，在 Home Assistant 中完成配置，再回来同步和绑定房间。</p>
      <h3>找不到对应的官方集成怎么办？</h3>
      <p>在“社区集成”里查找示例。Marketplace 需要 HA 2026.11 或更新版本和 HA 管理员账号。请先备份并核对项目来源。安装、更新和授权由你在 HA 中完成。</p>
      <h3>在哪里生成令牌？</h3>
      <p>打开 Home Assistant 的个人资料，在“安全”中创建长期访问令牌。建议使用独立账号。请勿把令牌发给他人。</p>
      <h3>为什么连接失败？</h3>
      <p>地址应能从中控后端访问。若使用 Docker，127.0.0.1 指向容器自身，.local 域名也可能无法解析。可填写 Home Assistant 的局域网 IP。检查端口、证书和令牌后再试。</p>
      <h3>设备和实体有什么区别？</h3>
      <p>一个设备可能提供多个实体，例如温度和湿度。部分实体不属于任何设备，也会出现在“实体”列表中。有稳定注册编号的实体可以单独绑定，包括同一设备的不同通道。</p>
      <h3>如何分配设备？</h3>
      <p>点“按实体分配”查看通道，再点“绑定房间”。每路分别继承所属房间的权限。旧整机仍共用房间，管理员可在“3D 家庭 → 布置设备”核对后拆分。更换房间会移除旧标记并立即使用新房间的权限。</p>
      <h3>断线后要重新绑定吗？</h3>
      <p>不用。网络恢复后点“重新连接”。令牌失效时进入“连接设置”，粘贴新令牌，测试通过后保存。房间和 3D 灯具关联会保留。</p>
      <h3>如何换成另一套 Home Assistant？</h3>
      <p>选择“连接设置 → 更换实例”。即使新旧实例地址一样，也要用这个入口。测试通过后核对受影响的绑定，再决定是否更换。</p>
      <h3>如何移除连接？</h3>
      <p>进入“连接设置”并断开连接，再到 Home Assistant 中撤销不再使用的令牌。</p>
    </div>
  </Modal>
  return <Modal title="房间管理帮助" close={close}>
    <div className="guide">
      {canEdit ? <>
        <h3>如何添加房间？</h3>
        <p>选择“添加房间”，输入名称并选择类型。面积可以稍后填写，已填写的面积会计入房间页汇总。</p>
        <h3>如何设置成员的房间权限？</h3>
        <p>点头像进入“成员管理”，选择成员旁的“房间权限”。新成员和新房间默认无权限。保存后，成员无需重新登录。</p>
        <h3>如何修改或删除？</h3>
        <p>点开房间查看详情，再选择编辑或删除。修改名称和类型会保留原来的房间编号。</p>
      </> : <>
        <h3>如何查看房间？</h3>
        <p>这里只显示管理员授权的房间。点开房间可查看你的权限。允许控制仅用于设备，添加、编辑和删除房间仍由管理员负责。</p>
      </>}
      <h3>如何控制灯光？</h3>
      <p>打开房间详情查看设备。管理员和获准控制该房间的成员可以开关单盏灯。其他实体、组灯和离线设备仅显示状态。</p>
      <h3>数据保存在哪里？</h3>
      <p>房间保存在当前中控的本地数据库。切换浏览器仍可看到同一份数据。连接中断时请先恢复服务，再检查保存结果。</p>
    </div>
  </Modal>
}
