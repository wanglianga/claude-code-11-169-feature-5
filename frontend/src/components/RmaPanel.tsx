import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  api, fen, fmtTime, ACTION_LABEL, INSPECT_LABEL, REFUND_STATUS_LABEL, RMA_STATUS_LABEL,
  RSV_STATUS_LABEL, SHIP_STATUS_LABEL, ApiError,
} from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, Field, Loading, Modal, StatusBadge, useToast } from './ui'

const CANCELABLE = ['SUBMITTED', 'NEED_PROOF', 'AWAIT_RETURN', 'RETURN_IN_TRANSIT', 'RETURN_ARRIVED', 'WAIT_REPLACEMENT_STOCK']

export default function RmaPanel({ rmaId, onChanged }: { rmaId: string; onChanged?: () => void }) {
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const [rma, setRma] = useState<any | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState<string>('')
  const [proof, setProof] = useState('')
  const [track, setTrack] = useState('')
  const [csNote, setCsNote] = useState('')
  const [cancelReason, setCancelReason] = useState('')
  const [showCancel, setShowCancel] = useState(false)
  const [adjOpen, setAdjOpen] = useState(false)
  const [adjReason, setAdjReason] = useState('')
  const [adjAmount, setAdjAmount] = useState('')
  const [inspect, setInspect] = useState<Record<string, { result: string; note: string }>>({})
  const [payMode, setPayMode] = useState('SUCCESS')

  const load = useCallback(async () => {
    setErr('')
    try {
      const d = await api.rma(rmaId)
      setRma(d)
      const init: Record<string, any> = {}
      d.items.forEach((i: any) => { init[i.id] = { result: i.inspect_status === 'PENDING' ? 'PASS' : i.inspect_status, note: i.inspect_note || '' } })
      setInspect(init)
    } catch (e: any) {
      setErr(e.message)
    }
  }, [rmaId])

  useEffect(() => { load() }, [load])

  const run = async (key: string, fn: () => Promise<any>, okMsg?: string) => {
    setBusy(key)
    try {
      await fn()
      if (okMsg) toast('success', okMsg)
      await load()
      onChanged?.()
    } catch (e) {
      const ae = e as ApiError
      toast('error', ae.message || '操作失败')
    } finally {
      setBusy('')
    }
  }

  if (err && !rma) return <div className="error-box">{err}</div>
  if (!rma) return <Loading />

  const role = user?.role
  const isOwner = role === 'customer' && rma.customer_id === user?.id
  const isStaff = role !== 'customer'
  const specOf = (sku: string) => rma.order_lines?.find((l: any) => l.sku_key === sku)
  const returnShipment = rma.shipments?.find((s: any) => s.kind === 'RETURN' && ['HANDED_OVER', 'ARRIVED', 'DELIVERED'].includes(s.status))
  const pendingReviews = rma.reviews?.filter((c: any) => c.status === 'PENDING') || []
  const canCancel = CANCELABLE.includes(rma.status) && (isOwner || role === 'admin' || role === 'cs')

  return (
    <div>
      {/* 概要 */}
      <Card>
        <div className="spread">
          <div className="row">
            <h2 style={{ fontSize: 18 }}>
              {rma.type === 'EXCHANGE' ? '🔄 同款同价换货单' : '↩️ 退货退款单'} {rma.id}
            </h2>
            <StatusBadge map={RMA_STATUS_LABEL} code={rma.status} />
            <Badge tone="blue">{rma.commitment_protocol === 'APPROVE_RESERVE_V1' ? '承诺协议：批准即预留' : rma.commitment_protocol}</Badge>
            {rma.converted_to_refund ? <Badge tone="orange">已由换货明确改退款</Badge> : null}
          </div>
          <div className="tiny">创建 {fmtTime(rma.created_at)}</div>
        </div>
        {(role === 'cs' || role === 'admin' || isOwner) && (
          <div className="mt-12">
            <button className="mini-link" onClick={() => nav('/collab')}>→ 供应商协同授权/问题（按单按件按字段限域）</button>
          </div>
        )}
        <dl className="kv mt-12">
          <dt>关联订单</dt><dd><a onClick={() => nav('/shop')}>{rma.order_id}</a>（原付款人：{rma.payer_user_id}）</dd>
          <dt>顾客</dt><dd>{rma.customer?.name || rma.customer_id} · {rma.customer_id}</dd>
          <dt>交付日期</dt><dd>{rma.order?.delivered_at ? fmtTime(rma.order.delivered_at) : <span style={{ color: 'var(--red)' }}>未知 —— 已要求/已提交补证，未使用下单日顶替</span>}
            {rma.proof_text ? <div className="tiny mt-8">补证：{rma.proof_text}（{fmtTime(rma.proof_submitted_at)}）</div> : null}</dd>
          <dt>客服处理</dt><dd>{rma.cs_actor_id ? `${rma.cs_actor_id} · ${fmtTime(rma.cs_decided_at)} · ${rma.cs_note || ''}` : '尚未处理'}</dd>
          {rma.customer_decision && <><dt>顾客明确选择</dt><dd>{rma.customer_decision === 'WAIT_RESTOCK' ? '继续等待补货' : '同意改退款'}（{fmtTime(rma.decision_at)}）</dd></>}
          {rma.cancel_reason && <><dt>撤销原因</dt><dd>{rma.cancel_reason}（{rma.cancel_actor_id} · {fmtTime(rma.cancelled_at)}）</dd></>}
        </dl>
      </Card>

      {/* 角色操作区 */}
      <Card title="处理操作（按角色与状态开放，所有动作留痕、不可覆写历史）">
        {/* 顾客：补证 */}
        {isOwner && ['SUBMITTED', 'NEED_PROOF'].includes(rma.status) && (
          <div className="notice notice-warn">交付日期未知时必须补证（物流签收凭证/交付证明）；客服不会用下单日期代替交付日期。</div>
        )}
        {isOwner && ['SUBMITTED', 'NEED_PROOF'].includes(rma.status) && (
          <div className="row" style={{ alignItems: 'flex-end' }}>
            <div style={{ flex: 1 }}><Field label="交付补证内容"><input value={proof} onChange={(e) => setProof(e.target.value)} placeholder="如：顺丰单号 SFxxxx，2026-11-17 本人签收" /></Field></div>
            <Button variant="primary" disabled={busy === 'proof' || !proof.trim()}
              onClick={() => run('proof', () => api.proof(rmaId, proof), '补证已提交，等待客服核验')}>提交补证</Button>
          </div>
        )}

        {/* 客服：核资格 */}
        {role === 'cs' && ['SUBMITTED', 'NEED_PROOF'].includes(rma.status) && (
          <div className="row mt-8" style={{ alignItems: 'flex-end' }}>
            <div style={{ flex: 1 }}><Field label="客服核验备注（30日售后期限 / 规格一致性 / 补证）"><input value={csNote} onChange={(e) => setCsNote(e.target.value)} placeholder="核验说明" /></Field></div>
            <Button variant="warn" disabled={busy === 'cs-req'} onClick={() => run('cs-req', () => api.csProofRequest(rmaId, csNote || '交付日期未知，请补充签收凭证'), '已要求顾客补证')}>要求补证</Button>
            <Button variant="danger" disabled={busy === 'cs-rej'} onClick={() => { if (confirm('确认驳回该售后申请？具体件将解除占用。')) run('cs-rej', () => api.csDecision(rmaId, 'REJECT', csNote), '已驳回') }}>驳回</Button>
            <Button variant="primary" disabled={busy === 'cs-app'} onClick={() => run('cs-app', () => api.csDecision(rmaId, 'APPROVE', csNote || '资格与约定核验通过'),
              rma.type === 'EXCHANGE' ? '已批准：同款替换件在同一事务内尝试预留（承诺形成）' : '已批准，等待顾客寄回')}>
              核验通过并{rma.type === 'EXCHANGE' ? '批准换货/预留' : '批准退货'}
            </Button>
          </div>
        )}

        {/* 顾客：交寄 */}
        {isOwner && ['AWAIT_RETURN', 'WAIT_REPLACEMENT_STOCK'].includes(rma.status) && !returnShipment && (
          <div className="row mt-8" style={{ alignItems: 'flex-end' }}>
            <div style={{ flex: 1 }}><Field label="退件承运单号（可留空，本地演练承运自动生成）"><input value={track} onChange={(e) => setTrack(e.target.value)} placeholder="如 RT-LIN-001" /></Field></div>
            <Button variant="primary" disabled={busy === 'hand'} onClick={() => run('hand', () => api.handover(rmaId, track || undefined), '已登记交寄，承运揽收记录已生成')}>登记交寄（顾客交承运）</Button>
          </div>
        )}
        {returnShipment && <div className="flow-note mt-8">退件包裹：{returnShipment.tracking_no} · {SHIP_STATUS_LABEL[returnShipment.status]} · 交寄 {fmtTime(returnShipment.handed_at)} · 到场 {fmtTime(returnShipment.arrived_at)}</div>}

        {/* 仓管：到场登记 */}
        {role === 'warehouse' && rma.shipments?.some((s: any) => s.kind === 'RETURN' && s.status === 'HANDED_OVER') && (
          <div className="mt-8">
            {rma.shipments.filter((s: any) => s.kind === 'RETURN' && s.status === 'HANDED_OVER').map((s: any) => (
              <Button key={s.id} variant="warn" size="sm" disabled={busy === 'arr' + s.id}
                onClick={() => run('arr' + s.id, () => api.returnArrive(s.id), '包裹到场已记录（到场≠验收合格）')}>
                登记包裹到场 · {s.tracking_no}
              </Button>
            ))}
          </div>
        )}

        {/* 仓管：逐件验收 */}
        {role === 'warehouse' && rma.status === 'RETURN_ARRIVED' && (
          <div className="mt-12">
            <div className="section-title">逐件验收（每件独立记录合格 / 错物 / 少件 / 损坏）</div>
            {rma.items.map((i: any) => (
              <div key={i.id} className="unit-pick" style={{ cursor: 'default', flexDirection: 'column', alignItems: 'stretch' }}>
                <div className="spread">
                  <b>{i.unit_no}</b>
                  <span className="tiny">{specOf(i.sku_key)?.spec_name || i.sku_key} · 原实付 {fen(i.unit_price_fen)}</span>
                </div>
                <div className="row mt-8">
                  <select style={{ width: 170 }} value={inspect[i.id]?.result || 'PASS'}
                    onChange={(e) => setInspect((p) => ({ ...p, [i.id]: { ...(p[i.id] || {}), result: e.target.value } }))}>
                    <option value="PASS">合格</option>
                    <option value="WRONG_ITEM">错物 / 规格不符</option>
                    <option value="MISSING">少件 / 未见该件</option>
                    <option value="DAMAGED">损坏</option>
                  </select>
                  <input style={{ flex: 1 }} placeholder="验收备注（拆包清点 / 差异说明）"
                    value={inspect[i.id]?.note || ''}
                    onChange={(e) => setInspect((p) => ({ ...p, [i.id]: { ...(p[i.id] || {}), note: e.target.value } }))} />
                </div>
              </div>
            ))}
            <Button variant="primary" disabled={busy === 'insp'} onClick={() => run('insp',
              () => api.inspect(rmaId, rma.items.map((i: any) => ({ item_id: i.id, result: inspect[i.id]?.result || 'PASS', note: inspect[i.id]?.note || null }))),
              '逐件验收结果已记录；不符项已生成非原经办复核单')}>提交逐件验收</Button>
          </div>
        )}

        {/* 争议复核（非原经办） */}
        {role === 'warehouse' && pendingReviews.map((c: any) => (
          <div key={c.id} className="notice notice-red mt-12">
            <b>仓检差异复核单 {c.id}</b>：{INSPECT_LABEL[c.discrepancy_type]} · 原经办 {c.original_actor_id}
            {user?.id === c.original_actor_id
              ? <div>⚠️ 你是该验收的原经办，按职责分离不能自审；请切换 wh02（李复核）账号处理。</div>
              : <div className="row mt-8">
                <Button size="sm" variant="danger" disabled={busy === 'rv' + c.id}
                  onClick={() => { if (confirm('确认维持不符？该件将不退款并释放其替换预留（如有）。')) run('rv' + c.id, () => api.review(c.id, 'CONFIRM', '复核确认差异'), '已维持不符并处理占用') }}>维持不符</Button>
                <Button size="sm" variant="success" disabled={busy === 'rv' + c.id}
                  onClick={() => run('rv' + c.id, () => api.review(c.id, 'OVERTURN', '复核改判合格，实物入隔离桶'), '已改判合格')}>改判合格</Button>
              </div>}
          </div>
        ))}

        {/* 顾客：缺货选择 */}
        {isOwner && rma.status === 'WAIT_REPLACEMENT_STOCK' && (
          <div className="notice notice-warn mt-12">
            当前同款替换件没有可售库存，<b>客服批准本身不保证现货</b>。请明确选择：继续等待补货（到货按队列预留并发货），或同意改为按合格件原实付退款。
            <div className="row mt-8">
              <Button variant="primary" disabled={busy === 'wait'} onClick={() => run('wait', () => api.decision(rmaId, 'WAIT_RESTOCK'), '已记录：继续等待补货')}>我选择继续等补货</Button>
              <Button variant="warn" disabled={busy === 'switch'} onClick={() => { if (confirm('确认改为退款？将取消本单等待中的替换预留，并按合格件退款。')) run('switch', () => api.decision(rmaId, 'SWITCH_REFUND'), '已明确改退款，财务将按合格件办理') }}>我同意改退款</Button>
            </div>
          </div>
        )}

        {/* 顾客：请求退款 / 换货后调整 */}
        {isOwner && !['COMPLETED'].includes(rma.status) && (
          <div className="mt-12 row">
            <Button variant="ghost" disabled={busy === 'reqrf'} onClick={() => run('reqrf', () => api.requestRefund(rmaId), '退款诉求已受理')}>申请退款</Button>
            {rma.type === 'EXCHANGE' && <Button variant="ghost" onClick={() => { setAdjReason(''); setAdjAmount(String(rma.items.reduce((s: number, i: any) => s + i.unit_price_fen, 0) / 100)); setAdjOpen(true) }}>换货已发后仍要退钱？提交调整</Button>}
          </div>
        )}

        {/* 撤销 */}
        {canCancel && (
          <div className="mt-12">
            {!showCancel ? <Button variant="danger" size="sm" onClick={() => setShowCancel(true)}>撤销该申请</Button> : (
              <div className="row" style={{ alignItems: 'flex-end' }}>
                <div style={{ flex: 1 }}><Field label="撤销原因（仅释放本单本件未消耗的替换预留）"><input value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} placeholder="如：不想要了 / 未寄回" /></Field></div>
                <Button variant="danger" disabled={busy === 'cancel'} onClick={() => run('cancel', () => api.cancel(rmaId, cancelReason || '顾客撤销'), '申请已撤销，本单预留已释放，具体件解锁')}>确认撤销</Button>
                <Button onClick={() => setShowCancel(false)}>取消</Button>
              </div>
            )}
          </div>
        )}

        {/* 财务：退款操作 */}
        {role === 'finance' && rma.refunds?.filter((f: any) => ['DRAFT', 'UNKNOWN', 'FAILED', 'PAYING'].includes(f.status)).map((f: any) => (          <div key={f.id} className="notice notice-info mt-12">
            退款号 <span className="mono">{f.id}</span> · 金额 <b>{fen(f.amount_fen)}</b> → 原付款人 {f.payer_user_id} · 状态 <StatusBadge map={REFUND_STATUS_LABEL} code={f.status} />
            <div className="row mt-8">
              {f.status === 'DRAFT' || f.status === 'FAILED' ? (
                <>
                  <select style={{ width: 190 }} value={payMode} onChange={(e) => setPayMode(e.target.value)}>
                    <option value="SUCCESS">演练支付：正常回执</option>
                    <option value="LOST">演练支付：回执丢失（网关已处理）</option>
                    <option value="FAILED">演练支付：明确失败</option>
                  </select>
                  <Button variant="primary" size="sm" disabled={busy === 'pay' + f.id}
                    onClick={() => run('pay' + f.id, () => api.refundSubmit(f.id, payMode), payMode === 'LOST' ? '已发起：回执丢失，请按原退款号查询' : '退款支付完成')}>发起退款</Button>
                </>
              ) : null}
              {f.status === 'UNKNOWN' && (
                <Button variant="warn" size="sm" disabled={busy === 'q' + f.id}
                  onClick={() => run('q' + f.id, () => api.refundQuery(f.id), '已按原退款号查询网关结果（幂等，不另退）')}>按原退款号查询结果</Button>
              )}
            </div>
          </div>
        ))}

        {/* 补发岗：发货 / 妥投 */}
        {role === 'dispatch' && rma.status === 'REPLACEMENT_READY' && (
          <div className="mt-12">
            <Button variant="success" disabled={busy === 'ship'} onClick={() => run('ship', () => api.shipReplacement(rmaId, {}), '替换件已真实出库并交本地承运（预留转消耗）')}>办理替换件真实发货</Button>
          </div>
        )}
        {(role === 'dispatch' || role === 'warehouse' || role === 'admin') && rma.shipments?.filter((s: any) => s.kind === 'REPLACEMENT' && s.status === 'HANDED_OVER').map((s: any) => (
          <div key={s.id} className="mt-8">
            <Button size="sm" variant="primary" disabled={busy === 'del' + s.id}
              onClick={() => run('del' + s.id, () => api.shipmentDeliver(s.id), '替换包裹已妥投，售后单办结')}>模拟承运妥投 · {s.tracking_no}</Button>
          </div>
        ))}
      </Card>

      {/* 明细三栏 */}
      <div className="grid grid-2">
        <Card title={`具体件与逐件验收（${rma.items?.length || 0}）`}>
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr><th>具体件号</th><th>规格 / 原实付</th><th>验收</th><th>复核</th></tr></thead>
              <tbody>
                {rma.items.map((i: any) => (
                  <tr key={i.id}>
                    <td className="mono">{i.unit_no}</td>
                    <td><div>{specOf(i.sku_key)?.spec_name || i.sku_key}</div><div className="tiny">{fen(i.unit_price_fen)}</div></td>
                    <td><Badge tone={i.inspect_status === 'PASSED' ? 'green' : i.inspect_status === 'PENDING' ? 'gray' : 'red'}>{INSPECT_LABEL[i.inspect_status]}</Badge>
                      {i.inspect_note && <div className="tiny mt-8">{i.inspect_note}</div>}</td>
                    <td>{i.review_status === 'NONE' ? '—' : <Badge tone={i.review_status === 'CONFIRMED' ? 'red' : i.review_status === 'OVERTURNED' ? 'green' : 'amber'}>
                      {({ PENDING: '待复核', CONFIRMED: '维持不符', OVERTURNED: '改判合格' } as any)[i.review_status]}</Badge>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>

        <Card title="替换库存预留（库存承诺台账）">
          {rma.reservations?.length ? (
            <div>
              {rma.reservations.map((r: any) => (
                <div key={r.id} className="check-row">
                  <span className="check-icon" style={{ background: r.status === 'ACTIVE' ? 'var(--violet)' : r.status === 'CONSUMED' ? 'var(--green)' : 'var(--ink-3)' }}>●</span>
                  <div>
                    <div><span className="mono">{r.id}</span> · {r.sku_key} × {r.qty} <StatusBadge map={RSV_STATUS_LABEL} code={r.status} /></div>
                    <div className="tiny">创建 {fmtTime(r.created_at)}{r.activated_at ? ` · 形成承诺 ${fmtTime(r.activated_at)}` : ''}{r.consumed_at ? ` · 出库消耗 ${fmtTime(r.consumed_at)}` : r.released_at ? ` · 释放 ${fmtTime(r.released_at)}` : ''}</div>
                  </div>
                </div>
              ))}
              <div className="flow-note">预留是对在库的承诺性占用，不等于出库；撤销只释放本单未消耗预留；发出后预留转 CONSUMED，不再回到可售。</div>
            </div>
          ) : <Empty text="该单无替换预留（退货退款或尚未到换货预留环节）" />}
        </Card>
      </div>

      <div className="grid grid-2">
        <Card title="承运包裹记录（交寄 / 到场 / 验收分别记录）">
          {rma.shipments?.length ? (
            <div className="table-wrap">
              <table className="tbl">
                <thead><tr><th>类型</th><th>运单号</th><th>状态</th><th>时间</th></tr></thead>
                <tbody>
                  {rma.shipments.map((s: any) => (
                    <tr key={s.id}>
                      <td>{({ RETURN: '顾客退件', REPLACEMENT: '商家补发', SALE_DELIVERY: '销售妥投' } as any)[s.kind]}</td>
                      <td className="mono">{s.tracking_no}</td>
                      <td><Badge tone={s.status === 'DELIVERED' ? 'green' : s.status === 'CANCELLED' ? 'gray' : 'blue'}>{SHIP_STATUS_LABEL[s.status] || s.status}</Badge></td>
                      <td className="tiny">{fmtTime(s.handed_at || s.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty text="暂无运单" />}
        </Card>

        <Card title="退款记录（始终按合格件原实付 → 原付款人）">
          {rma.refunds?.length ? (
            <div className="table-wrap">
              <table className="tbl">
                <thead><tr><th>退款号</th><th>金额</th><th>状态</th><th>调整单</th></tr></thead>
                <tbody>
                  {rma.refunds.map((f: any) => (
                    <tr key={f.id}>
                      <td className="mono">{f.id}</td>
                      <td><b>{fen(f.amount_fen)}</b></td>
                      <td><StatusBadge map={REFUND_STATUS_LABEL} code={f.status} /></td>
                      <td className="tiny">{f.adjustment_id ? <span className="mono">{f.adjustment_id}</span> : '普通退款'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty text="暂无退款单（验收合格后由系统按合格件生成）" />}
        </Card>
      </div>

      <Card title="完整事件时间线（历史只追加，不覆写）">
        <ul className="timeline">
          {rma.events?.map((e: any) => {
            const bad = ['INSPECT_DISCREPANCY', 'PAY_RESULT_UNKNOWN', 'REFUND_PAY_FAILED', 'CS_REJECT'].includes(e.action)
            const ok = ['INSPECT_PASS', 'REFUND_PAID', 'REFUND_PAID_VIA_QUERY', 'REPLACEMENT_SHIP', 'RMA_COMPLETED', 'RESERVE_ACTIVE'].includes(e.action)
            return (
              <li key={e.id} className={bad ? 't-bad' : ok ? 't-ok' : e.action === 'CANCEL' ? 't-warn' : ''}>
                <span className="dot" />
                <div className="t-head">
                  <span className="t-action">{ACTION_LABEL[e.action] || e.action}</span>
                  <span className="t-time">{fmtTime(e.ts)} · {e.actor_id}（{e.role}）</span>
                </div>
                {e.detail && <div className="t-detail">{e.detail}</div>}
              </li>
            )
          })}
        </ul>
      </Card>

      <Modal open={adjOpen} title="提交「换货后退款」获准调整" onClose={() => setAdjOpen(false)}>
        <div className="notice notice-warn">换货替换件已真实发出履约，直接退原款会构成双履约。该申请将生成调整单，经客服另核、财务批准后以独立退款号付款；原换货与出库历史保持不变。</div>
        <Field label="调整原因与处理约定（如顾客退回替换件 / 协商金额）">
          <textarea value={adjReason} onChange={(e) => setAdjReason(e.target.value)} placeholder="请说明换货后又请求退钱的原因与约定" />
        </Field>
        <Field label="调整退款金额（元，默认原实付合计）">
          <input value={adjAmount} onChange={(e) => setAdjAmount(e.target.value)} />
        </Field>
        <div className="row right">
          <Button onClick={() => setAdjOpen(false)}>取消</Button>
          <Button variant="primary" disabled={busy === 'adj'} onClick={() => run('adj', async () => {
            const fenAmount = Math.round(parseFloat(adjAmount || '0') * 100)
            return api.moneyAdjustment(rmaId, adjReason || '换货后退款调整申请', fenAmount > 0 ? fenAmount : undefined)
          }, '调整申请已提交，等待客服另核')}>提交调整申请</Button>
        </div>
      </Modal>
    </div>
  )
}
