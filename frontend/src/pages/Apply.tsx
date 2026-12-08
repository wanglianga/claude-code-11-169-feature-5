import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api, fen } from '../api'
import { useAuth } from '../auth'
import { Button, Card, ErrorBox, Field, Loading, useToast } from '../components/ui'

export default function Apply() {
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const [params] = useSearchParams()
  const [orders, setOrders] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [orderId, setOrderId] = useState(params.get('order') || '')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [type, setType] = useState<'RETURN_REFUND' | 'EXCHANGE'>('EXCHANGE')
  const [reason, setReason] = useState('')
  const [proof, setProof] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    api.orders().then((os) => {
      // 顾客只看自己的订单；admin 可代看全部但申请接口以其身份（u_lin 逻辑仅在 shop 购买）——申请页仅顾客使用
      const mine = user?.role === 'customer' ? os.filter((o) => o.customer_id === user.id) : os
      setOrders(mine)
      const preUnit = params.get('unit')
      if (preUnit) setSelected(new Set([preUnit]))
      if (params.get('order')) setOrderId(params.get('order')!)
    }).finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const order = useMemo(() => orders.find((o) => o.id === orderId), [orders, orderId])
  const deliveredUnits = useMemo(() => (order?.units || []).filter((u: any) => u.status === 'DELIVERED'), [order])
  const unknownDelivery = order && !order.delivered_at
  const sameSpec = useMemo(() => {
    const skus = new Set((order?.units || []).filter((u: any) => selected.has(u.id)).map((u: any) => u.sku_key))
    return skus.size <= 1
  }, [order, selected])

  const toggle = (uid: string, disabled: boolean) => {
    if (disabled) return
    setSelected((s) => {
      const n = new Set(s)
      if (n.has(uid)) n.delete(uid); else n.add(uid)
      return n
    })
  }

  const submit = async () => {
    setError('')
    if (!orderId) return setError('请选择订单')
    if (selected.size === 0) return setError('请至少选择一个具体件')
    if (!sameSpec) return setError('一张申请只能包含同一精确规格（SKU）的具体件；同型号不同规格不可混用')
    if (unknownDelivery && !proof.trim()) return setError('该订单交付日期未知，必须先补交付凭证，不能改用下单日期')
    setSubmitting(true)
    try {
      const r = await api.apply({
        order_id: orderId, unit_ids: [...selected], type, reason,
        proof_text: unknownDelivery ? proof : (proof || null),
      })
      toast('success', `售后单 ${r.id} 已提交，等待客服核资格`)
      nav(`/rma/${r.id}`)
    } catch (e: any) {
      setError(e.message)
    } finally {
      setSubmitting(false)
    }
  }

  if (loading) return <Loading />

  return (
    <>
      <div className="page-head">
        <h1>申请退货退款 / 同款同价换货</h1>
        <p>
          仅可对<b>已完成交付</b>订单中的<b>具体件</b>发起；金额按订单行快照的整数分实付单价计算。
          换货只发与原物<b>完全相同规格</b>的获准同款，不会按同型号名混用规格。
        </p>
      </div>

      <div className="notice notice-info">
        库存承诺时点（本平台落实的协议）：<b>客服批准换货的同一事务内，替换件即从可售转为预留</b>；
        批准≠已补发。若批准时无现货，申请会进入等待并明确提示，你可选择继续等补货或改退款。详见
        <a onClick={() => nav('/commitment')}> 承诺说明页</a>。
      </div>

      {error && <ErrorBox text={error} />}

      <Card title="第 1 步：选择已交付订单">
        {orders.length === 0 ? <p className="muted">没有可申请的订单。可先到商城下单（演练支付后即时交付），或使用 lin 账号的种子订单。</p> : (
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr><th></th><th>订单号</th><th>下单时间</th><th>交付时间</th><th>金额</th><th>状态</th></tr></thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.id} className="clickable" onClick={() => { setOrderId(o.id); setSelected(new Set()) }}
                    style={{ background: o.id === orderId ? 'var(--brand-soft)' : undefined }}>
                    <td><input type="radio" checked={o.id === orderId} readOnly /></td>
                    <td className="mono">{o.id}</td>
                    <td className="tiny">{o.created_at.replace('T', ' ').slice(0, 16)}</td>
                    <td className="tiny">{o.delivered_at ? o.delivered_at.replace('T', ' ').slice(0, 16) : <span style={{ color: 'var(--red)' }}>未知，需补证</span>}</td>
                    <td>{fen(o.total_fen)}</td>
                    <td>{o.status === 'DELIVERED' ? '已交付' : o.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {order && (
        <>
          <Card title="第 2 步：勾选要售后的具体件（同一具体件不能同时占两张未结束申请）">
            {order.units?.map((u: any) => {
              const disabled = u.status !== 'DELIVERED'
              const line = order.lines?.find((l: any) => l.id === u.line_id)
              return (
                <label key={u.id} className={`unit-pick ${disabled ? 'disabled' : ''}`}>
                  <input type="checkbox" checked={selected.has(u.id)} disabled={disabled} onChange={() => toggle(u.id, disabled)} />
                  <div style={{ flex: 1 }}>
                    <div className="spread">
                      <b className="mono">{u.unit_no}</b>
                      <span className="tiny">{line?.product_title} · {line?.spec_name} · 实付 {fen(line?.unit_price_fen)}</span>
                    </div>
                    <div className="tiny mt-8">
                      状态：{u.status === 'DELIVERED' ? <BadgeLite>可申请</BadgeLite>
                        : u.status === 'IN_RMA' ? <>已在未结束售后单 <span className="mono">{u.current_rma_id}</span> 中占用</>
                        : u.status === 'RETURNED_QUARANTINE' ? '已退回入保管桶' : u.status}
                    </div>
                  </div>
                </label>
              )
            })}
            {!sameSpec && <div className="error-box mt-8">所选具体件分属不同规格（SKU），不能混在一张申请；请按规格分别申请。</div>}
          </Card>

          <Card title="第 3 步：选择售后方式与约定">
            <div className="radio-cards">
              <div className={`radio-card ${type === 'EXCHANGE' ? 'active' : ''}`} onClick={() => setType('EXCHANGE')}>
                <h4>🔄 同款同价换货</h4>
                <p>原物逐件验收合格后，发出与所选具体件<b>完全相同规格</b>的获准替换件；批准时即形成替换库存预留（有现货时）。</p>
              </div>
              <div className={`radio-card ${type === 'RETURN_REFUND' ? 'active' : ''}`} onClick={() => setType('RETURN_REFUND')}>
                <h4>↩️ 退货退款</h4>
                <p>退回具体件经逐件验收合格后，仅按<b>合格可退件</b>的原实付单价，退款到<b>原付款人</b>；少件/错物/损坏件独立核查。</p>
              </div>
            </div>

            <div className="mt-12">
              <Field label="申请原因（选填）">
                <textarea value={reason} onChange={(e) => setReason(e.target.value)} placeholder="如：尺寸不符 / 功能故障 / 拆包少件…" />
              </Field>
            </div>

            {unknownDelivery && (
              <div className="notice notice-warn">
                该订单<b>交付日期未知</b>。按商家规则不能改用下单日期计算 30 日售后期限，请补充交付凭证（物流签收号、签收照片说明等）。
                <Field label="交付补证内容" required hint="提交后客服将核验；无补证的申请不能被批准">
                  <input value={proof} onChange={(e) => setProof(e.target.value)} placeholder="如：顺丰单号 SFxxxx，2026-11-20 由本人签收" />
                </Field>
              </div>
            )}
            {!unknownDelivery && (
              <Field label="补充说明 / 凭证（选填）">
                <input value={proof} onChange={(e) => setProof(e.target.value)} placeholder="其他需要客服知晓的约定或凭证" />
              </Field>
            )}

            <div className="row right mt-12">
              <Button onClick={() => nav('/shop')}>返回订单</Button>
              <Button variant="primary" disabled={submitting} onClick={submit}>{submitting ? '提交中…' : `提交${type === 'EXCHANGE' ? '换货' : '退货退款'}申请（已选 ${selected.size} 件）`}</Button>
            </div>
          </Card>
        </>
      )}
    </>
  )
}

function BadgeLite({ children }: { children: any }) {
  return <span style={{ background: 'var(--green-soft)', color: 'var(--green)', borderRadius: 999, padding: '1px 8px', fontWeight: 600 }}>{children}</span>
}
