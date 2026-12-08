import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fen, fmtTime } from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, CheckList, Empty, Loading, Modal, useToast } from '../components/ui'
import ScenarioView from '../components/ScenarioView'

export default function Dispatch() {
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const [inv, setInv] = useState<any[]>([])
  const [ledger, setLedger] = useState<any[]>([])
  const [waitlist, setWaitlist] = useState<any[]>([])
  const [wb, setWb] = useState<any>(null)
  const [rep, setRep] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const [restockSku, setRestockSku] = useState('')
  const [qty, setQty] = useState(1)
  const [busy, setBusy] = useState('')
  const [raceResult, setRaceResult] = useState<any>(null)
  const [reconOpen, setReconOpen] = useState(false)

  const load = async () => {
    const [i, l, w, wb] = await Promise.all([api.inventory(), api.ledger(undefined), api.waitlist(), api.workbench()])
    setInv(i); setLedger(l.slice(0, 80)); setWaitlist(w); setWb(wb)
    if (!restockSku && i.length) setRestockSku(i[0].sku_key)
    setLoading(false)
  }
  useEffect(() => { load().catch((e) => toast('error', e.message)) }, [])

  const restock = async () => {
    setBusy('restock')
    try {
      const r = await api.restock(restockSku, qty, '演练补货入库')
      toast('success', `补货 ${qty} 件到仓；队列分配 ${r.allocations.length} 项`)
      await load()
    } catch (e: any) { toast('error', e.message) } finally { setBusy('') }
  }
  const ship = async (r: any) => {
    setBusy('ship' + r.id)
    try {
      await api.shipReplacement(r.id, {})
      toast('success', `售后单 ${r.id} 替换件已真实出库交承运`)
      await load()
    } catch (e: any) { toast('error', e.message) } finally { setBusy('') }
  }
  const deliver = async (s: any) => {
    setBusy('del' + s.id)
    try {
      await api.shipmentDeliver(s.id)
      toast('success', `运单 ${s.tracking_no} 已妥投`)
      await load()
    } catch (e: any) { toast('error', e.message) } finally { setBusy('') }
  }
  const runRace = async () => {
    setBusy('race')
    try {
      const r = await api.runScenario('last-unit-race')
      setRaceResult(r)
      if (!r.ok) toast('error', '竞争剧本存在失败断言')
      await load()
    } catch (e: any) { toast('error', e.message) } finally { setBusy('') }
  }
  const reconcile = async () => {
    setBusy('recon')
    try {
      const r = await api.reconcile()
      setRep(r); setReconOpen(true)
    } catch (e: any) { toast('error', e.message) } finally { setBusy('') }
  }

  if (loading) return <Loading />
  const dispatchQueue = wb?.dispatch_queue || []
  const shipQueue = wb?.ship_queue || []

  return (
    <>
      <div className="page-head">
        <h1>替换库存与真实补发</h1>
        <p>三个库存桶严格分账：<b>on_hand 可售在库（含已预留）</b>、<b>reserved 换货预留</b>、<b>quarantine 退回隔离保管</b>。预留≠出库；发货同时扣减在库与预留。</p>
      </div>

      <div className="row mt-0" style={{ marginBottom: 16 }}>
        <Button variant="primary" onClick={reconcile} disabled={busy === 'recon'}>运行钱物对账</Button>
        <Button variant="warn" onClick={runRace} disabled={busy === 'race'}>{busy === 'race' ? '竞争演算中…' : '演示：旧库存页抢末件（真实并发）'}</Button>
        <Button onClick={() => nav('/drill')}>打开演练中心全部剧本</Button>
      </div>

      <Card title="库存分账总览（按精确规格 SKU）">
        <div className="table-wrap"><table className="tbl">
          <thead><tr><th>SKU / 规格</th><th>型号</th><th>实付挂牌价</th><th>在库 on_hand</th><th>预留 reserved</th><th>隔离 quarantine</th><th>可售 available</th></tr></thead>
          <tbody>{inv.map((s) => (
            <tr key={s.sku_key}>
              <td><b>{s.title}</b><div className="tiny mono">{s.sku_key} · {s.spec_name}</div></td>
              <td>{s.model}</td>
              <td>{fen(s.list_price_fen)}</td>
              <td>{s.stock_on_hand}</td>
              <td><Badge tone="violet">{s.stock_reserved}</Badge></td>
              <td><Badge tone="orange">{s.stock_quarantine}</Badge></td>
              <td><b style={{ color: s.available > 0 ? 'var(--green)' : 'var(--red)' }}>{s.available}</b></td>
            </tr>
          ))}</tbody>
        </table></div>
        <div className="row mt-12" style={{ alignItems: 'flex-end' }}>
          <div style={{ width: 320 }}>
            <label className="field"><span className="field-label">本地演练补货（入库触发 FIFO 等待队列分配）</span>
              <select value={restockSku} onChange={(e) => setRestockSku(e.target.value)}>
                {inv.map((s) => <option key={s.sku_key} value={s.sku_key}>{s.sku_key} · {s.spec_name}</option>)}
              </select>
            </label>
          </div>
          <div style={{ width: 110 }}><label className="field"><span className="field-label">数量</span><input type="number" min={1} value={qty} onChange={(e) => setQty(Number(e.target.value))} /></label></div>
          <Button variant="success" disabled={busy === 'restock' || !['admin', 'dispatch', 'warehouse'].includes(user?.role || '')} onClick={restock}>补货入库</Button>
          {!['admin', 'dispatch', 'warehouse'].includes(user?.role || '') && <span className="tiny">补货需 dispatch/warehouse/admin 角色</span>}
        </div>
      </Card>

      <div className="grid grid-2">
        <Card title={`待补发队列（验收合格且预留有效，${dispatchQueue.length}）`}>
          {dispatchQueue.length === 0 ? <Empty text="暂无待补发换货单（运行五日样例后可看到 A 单）" /> : (
            <div className="table-wrap"><table className="tbl">
              <thead><tr><th>售后单</th><th>顾客</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>{dispatchQueue.map((r: any) => (
                <tr key={r.id}><td className="mono">{r.id}</td><td>{r.customer_id}</td>
                  <td><Badge tone="violet">{r.status}</Badge></td>
                  <td><Button size="sm" variant="success" disabled={busy === 'ship' + r.id || !['dispatch', 'admin'].includes(user?.role || '')} onClick={() => ship(r)}>办理真实发货</Button></td></tr>
              ))}</tbody>
            </table></div>
          )}
        </Card>
        <Card title={`已发货·待承运妥投（${shipQueue.length}）`}>
          {shipQueue.length === 0 ? <Empty text="暂无在途替换包裹" /> : (
            <div className="table-wrap"><table className="tbl">
              <thead><tr><th>运单号</th><th>售后单</th><th>操作</th></tr></thead>
              <tbody>{shipQueue.map((s: any) => (
                <tr key={s.id}><td className="mono">{s.tracking_no}</td><td className="mono">{s.rma_id}</td>
                  <td><Button size="sm" variant="primary" disabled={busy === 'del' + s.id} onClick={() => deliver(s)}>模拟妥投</Button></td></tr>
              ))}</tbody>
            </table></div>
          )}
        </Card>
      </div>

      <div className="grid grid-2">
        <Card title={`等待队列（FIFO：换货等待预留 / 销售等待补货，${waitlist.filter((w) => w.status === 'WAITING').length} 等待中）`}>
          {waitlist.length === 0 ? <Empty text="队列为空" /> : (
            <div className="table-wrap"><table className="tbl">
              <thead><tr><th>类型</th><th>SKU</th><th>关联</th><th>数量</th><th>状态</th><th>创建</th></tr></thead>
              <tbody>{waitlist.slice(0, 30).map((w: any) => (
                <tr key={w.id}>
                  <td>{w.kind === 'EXCHANGE' ? <Badge tone="violet">换货</Badge> : <Badge tone="blue">销售</Badge>}</td>
                  <td className="tiny mono">{w.sku_key}</td>
                  <td className="tiny mono">{w.ref_id}</td>
                  <td>{w.qty}</td>
                  <td><Badge tone={w.status === 'WAITING' ? 'amber' : w.status === 'ALLOCATED' ? 'green' : 'gray'}>{w.status}</Badge></td>
                  <td className="tiny">{fmtTime(w.created_at)}</td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
        </Card>

        <Card title="库存台账（append-only，最近 80 条）">
          <div className="table-wrap" style={{ maxHeight: 420, overflowY: 'auto' }}>
            <table className="tbl">
              <thead><tr><th>时间</th><th>SKU</th><th>变动(在/预/隔)</th><th>原因</th></tr></thead>
              <tbody>{ledger.map((l: any) => (
                <tr key={l.id}>
                  <td className="tiny nowrap">{fmtTime(l.ts)}</td>
                  <td className="tiny mono">{l.sku_key.split('-').slice(0, 3).join('-')}</td>
                  <td className="tiny mono">{l.delta_on_hand >= 0 ? '+' : ''}{l.delta_on_hand} / {l.delta_reserved >= 0 ? '+' : ''}{l.delta_reserved} / {l.delta_quarantine >= 0 ? '+' : ''}{l.delta_quarantine}</td>
                  <td><Badge tone={l.reason.includes('RELEASE') ? 'gray' : l.reason.includes('OUT') || l.reason.includes('SALE') ? 'red' : l.reason.includes('RESERVE') ? 'violet' : 'green'}>{l.reason}</Badge></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </Card>
      </div>

      <Modal open={reconOpen} wide title="钱物逐项对账结果" onClose={() => setReconOpen(false)}>
        {rep && (
          <>
            <div className={`notice ${rep.ok ? 'notice-ok' : 'notice-red'}`}>
              对账 {rep.summary.passed}/{rep.summary.total} 项通过；售后占用、实际保管、替换承诺与钱款逐项核对。
            </div>
            {rep.checks.map((c: any, i: number) => (
              <CheckList key={i} ok={c.ok}>{c.key || c.name}
                {!c.ok && <div className="tiny" style={{ color: 'var(--red)' }}>{JSON.stringify(c.detail)}</div>}
              </CheckList>
            ))}
          </>
        )}
      </Modal>

      <Modal open={!!raceResult} wide title="旧库存页抢末件 · 并发竞争演算" onClose={() => setRaceResult(null)}>
        {raceResult && <ScenarioView result={raceResult} />}
      </Modal>
    </>
  )
}
