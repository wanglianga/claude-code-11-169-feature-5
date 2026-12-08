import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fen, fmtTime, INSPECT_LABEL } from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, Loading, Modal, useToast } from '../components/ui'

export default function Warehouse() {
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const [wb, setWb] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const [inspectRma, setInspectRma] = useState<any | null>(null)
  const [detail, setDetail] = useState<any | null>(null)
  const [results, setResults] = useState<Record<string, { result: string; note: string }>>({})
  const [busy, setBusy] = useState(false)

  const load = () => api.workbench().then(setWb).finally(() => setLoading(false))
  useEffect(() => { load() }, [])

  const openInspect = async (r: any) => {
    const d = await api.rma(r.id)
    setDetail(d)
    const init: Record<string, any> = {}
    d.items.forEach((i: any) => { init[i.id] = { result: 'PASS', note: i.inspect_note || '' } })
    setResults(init)
    setInspectRma(r)
  }

  const arrive = async (sid: string, track: string) => {
    try {
      await api.returnArrive(sid)
      toast('success', `包裹 ${track} 已登记到场（仅实物到达，不代表验收合格）`)
      await load()
    } catch (e: any) { toast('error', e.message) }
  }

  const submitInspect = async () => {
    if (!detail) return
    setBusy(true)
    try {
      await api.inspect(detail.id, detail.items.map((i: any) => ({
        item_id: i.id, result: results[i.id]?.result || 'PASS', note: results[i.id]?.note || null,
      })))
      toast('success', '逐件验收已提交；不符项已生成复核单')
      setInspectRma(null); setDetail(null)
      await load()
    } catch (e: any) { toast('error', e.message) } finally { setBusy(false) }
  }

  const review = async (c: any, decision: 'CONFIRM' | 'OVERTURN') => {
    const note = window.prompt(decision === 'CONFIRM' ? '复核意见（维持不符）：' : '复核意见（改判合格）：',
      decision === 'CONFIRM' ? '复核清点/影像，确认差异' : '复核后确认合格')
    if (note === null) return
    try {
      await api.review(c.id, decision, note)
      toast('success', decision === 'CONFIRM' ? '已维持不符，占用与退款按差异处理' : '已改判合格，实物入隔离桶')
      await load()
    } catch (e: any) { toast('error', e.message) }
  }

  if (loading) return <Loading />
  const arriveQueue = wb?.arrive_queue || []
  const inspectQueue = wb?.inspect_queue || []
  const reviewQueue = wb?.review_queue || []

  return (
    <>
      <div className="page-head">
        <h1>仓检差异工作台</h1>
        <p>交寄、包裹到场、逐件验收合格与不符分别记录；客服不冒充实收。验收差异由<b>非原经办</b>复核（wh01 王仓验收，wh02 李复核复核）。</p>
      </div>

      <div className="stat-grid">
        <div className="stat tone-amber"><div className="num">{arriveQueue.length}</div><div className="lbl">已揽收·待登记到场</div></div>
        <div className="stat tone-orange"><div className="num">{inspectQueue.length}</div><div className="lbl">已到场·待逐件验收</div></div>
        <div className="stat tone-red"><div className="num">{reviewQueue.length}</div><div className="lbl">差异待复核（非原经办）</div></div>
        <div className="stat tone-green"><div className="num">{wb?.counts?.inspect ?? 0}</div><div className="lbl">验收队列总数</div></div>
      </div>

      <Card title="① 包裹到场登记（承运演练端）">
        {arriveQueue.length === 0 ? <Empty text="没有在途待到场的退件包裹" /> : (
          <div className="table-wrap"><table className="tbl">
            <thead><tr><th>运单号</th><th>售后单</th><th>承运</th><th>交寄时间</th><th>操作</th></tr></thead>
            <tbody>{arriveQueue.map((s: any) => (
              <tr key={s.id}>
                <td className="mono">{s.tracking_no}</td><td className="mono">{s.rma_id}</td>
                <td className="tiny">{s.carrier}</td><td className="tiny">{fmtTime(s.handed_at)}</td>
                <td><Button size="sm" variant="warn" onClick={() => arrive(s.id, s.tracking_no)}>登记包裹到场</Button></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>

      <Card title="② 逐件验收（每件一个结论）">
        {inspectQueue.length === 0 ? <Empty text="没有待验收售后单" /> : (
          <div className="table-wrap"><table className="tbl">
            <thead><tr><th>售后单</th><th>类型</th><th>顾客</th><th>到场时间</th><th>操作</th></tr></thead>
            <tbody>{inspectQueue.map((r: any) => (
              <tr key={r.id}>
                <td className="mono">{r.id}</td>
                <td>{r.type === 'EXCHANGE' ? <Badge tone="violet">换货</Badge> : <Badge tone="blue">退款</Badge>}</td>
                <td>{r.customer_id}</td><td className="tiny">{fmtTime(r.updated_at)}</td>
                <td><div className="row gap-8">
                  <Button size="sm" variant="primary" onClick={() => openInspect(r)}>逐件验收</Button>
                  <Button size="sm" onClick={() => nav(`/rma/${r.id}`)}>详情/时间线</Button>
                </div></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>

      <Card title="③ 仓检争议复核（职责分离：原经办不能自审）" className="mb-0">
        {reviewQueue.length === 0 ? <Empty text="没有待复核差异" /> : (
          <div className="table-wrap"><table className="tbl">
            <thead><tr><th>复核单</th><th>售后单/具体件</th><th>差异类型</th><th>原经办</th><th>备注</th><th>操作</th></tr></thead>
            <tbody>{reviewQueue.map((c: any) => {
              const self = user?.id === c.original_actor_id
              return (
                <tr key={c.id}>
                  <td className="mono">{c.id}</td>
                  <td className="mono tiny">{c.rma_id}<br />{c.unit_no} · {c.sku_key}</td>
                  <td><Badge tone="red">{INSPECT_LABEL[c.discrepancy_type]}</Badge></td>
                  <td>{c.original_actor_id}{self && <div className="tiny" style={{ color: 'var(--red)' }}>（当前账号即原经办，禁止自审）</div>}</td>
                  <td className="tiny" style={{ maxWidth: 260 }}>{c.note || '—'}</td>
                  <td>{self
                    ? <Badge tone="gray">请用 wh02 复核</Badge>
                    : <div className="row gap-8">
                      <Button size="sm" variant="danger" onClick={() => review(c, 'CONFIRM')}>维持不符</Button>
                      <Button size="sm" variant="success" onClick={() => review(c, 'OVERTURN')}>改判合格</Button>
                    </div>}</td>
                </tr>
              )
            })}</tbody>
          </table></div>
        )}
      </Card>

      <Modal open={!!inspectRma} wide title={`逐件验收 · ${inspectRma?.id || ''}`} onClose={() => { setInspectRma(null); setDetail(null) }}>
        {detail && (
          <>
            <div className="notice notice-info">请对照拆包实物逐件记录；错物须识别规格差异（同型号不同规格不可混用），少件/多塞一件独立核查。验收合格件进入隔离保管桶，不计可售。</div>
            {detail.items.map((i: any) => (
              <div key={i.id} className="unit-pick" style={{ cursor: 'default', flexDirection: 'column', alignItems: 'stretch' }}>
                <div className="spread">
                  <b className="mono">{i.unit_no}</b>
                  <span className="tiny">{i.sku_key} · 原实付 {fen(i.unit_price_fen)}</span>
                </div>
                <div className="row mt-8">
                  <select style={{ width: 190 }} value={results[i.id]?.result || 'PASS'}
                    onChange={(e) => setResults((p) => ({ ...p, [i.id]: { ...(p[i.id] || {}), result: e.target.value } }))}>
                    <option value="PASS">合格</option>
                    <option value="WRONG_ITEM">错物 / 规格不符</option>
                    <option value="MISSING">少件 / 未见该件</option>
                    <option value="DAMAGED">损坏</option>
                  </select>
                  <input style={{ flex: 1 }} placeholder="验收备注（拆包清点、错物描述、多塞物登记等）"
                    value={results[i.id]?.note || ''}
                    onChange={(e) => setResults((p) => ({ ...p, [i.id]: { ...(p[i.id] || {}), note: e.target.value } }))} />
                </div>
              </div>
            ))}
            <div className="row right mt-12">
              <Button onClick={() => { setInspectRma(null); setDetail(null) }}>取消</Button>
              <Button variant="primary" disabled={busy} onClick={submitInspect}>提交验收结果</Button>
            </div>
          </>
        )}
      </Modal>
    </>
  )
}
