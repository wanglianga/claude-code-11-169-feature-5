import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fen, fmtTime, REFUND_STATUS_LABEL } from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, Field, Loading, Modal, StatusBadge, useToast } from '../components/ui'

const FILTERS = [
  { key: '', label: '全部' }, { key: 'DRAFT', label: '待发起' }, { key: 'UNKNOWN', label: '回执未知' },
  { key: 'SUCCESS', label: '已成功' }, { key: 'FAILED', label: '失败' },
]

export default function Finance() {
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const [refunds, setRefunds] = useState<any[]>([])
  const [adjs, setAdjs] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [filter, setFilter] = useState('')
  const [payTarget, setPayTarget] = useState<any | null>(null)
  const [mode, setMode] = useState('SUCCESS')
  const [busy, setBusy] = useState(false)

  const load = () => Promise.all([api.refunds(), api.adjustments()]).then(([r, a]) => { setRefunds(r); setAdjs(a) }).finally(() => setLoading(false))
  useEffect(() => { load() }, [])

  const submitPay = async () => {
    if (!payTarget) return
    setBusy(true)
    try {
      const r = await api.refundSubmit(payTarget.id, mode)
      toast(mode === 'LOST' ? 'info' : 'success', mode === 'LOST'
        ? '支付回执丢失：退款置为 UNKNOWN，请按原退款号查询，系统不会另退'
        : `退款 ${fen(payTarget.amount_fen)} 已成功出款`)
      setPayTarget(null)
      await load()
    } catch (e: any) { toast('error', e.message) } finally { setBusy(false) }
  }
  const query = async (f: any) => {
    try {
      const r = await api.refundQuery(f.id)
      toast('success', `按原退款号查询：网关 ${r.gateway?.state}，退款状态 ${r.refund.status}`)
      await load()
    } catch (e: any) { toast('error', e.message) }
  }
  const reviewAdj = async (a: any, decision: 'APPROVE' | 'REJECT') => {
    const note = window.prompt(decision === 'APPROVE' ? '审批意见（批准调整）：' : '驳回原因：', decision === 'APPROVE' ? '另核属实，同意按调整方案付款' : '')
    if (note === null) return
    try { await api.reviewAdjustment(a.id, decision, note); toast('success', `调整单已${decision === 'APPROVE' ? '批准' : '驳回'}`); await load() }
    catch (e: any) { toast('error', e.message) }
  }
  const execAdj = async (a: any) => {
    try { await api.executeAdjustment(a.id); toast('success', '获准调整已执行：独立退款出款完成'); await load() }
    catch (e: any) { toast('error', e.message) }
  }

  if (loading) return <Loading />
  const shown = refunds.filter((f) => !filter || f.status === filter)
  const moneyAdjs = adjs.filter((a) => a.kind === 'MONEY_ADJUST')
  const invAdjs = adjs.filter((a) => a.kind !== 'MONEY_ADJUST')
  const canReview = user?.role === 'cs' || user?.role === 'admin'
  const canExecute = user?.role === 'finance' || user?.role === 'admin' || user?.role === 'warehouse'

  return (
    <>
      <div className="page-head">
        <h1>财务退款与获准调整</h1>
        <p>退款只按合格可退件的<b>原实付单价</b>付给<b>原付款人</b>；支付结果未知按原退款号查询、幂等入账；真实付款只能经审批后的调整执行。</p>
      </div>

      <div className="tabs">
        {FILTERS.map((f) => <button key={f.key} className={`tab ${filter === f.key ? 'active' : ''}`} onClick={() => setFilter(f.key)}>{f.label}</button>)}
      </div>

      <Card title={`退款单（${shown.length}）`}>
        {shown.length === 0 ? <Empty text="暂无退款单。验收合格后系统会按合格件自动生成退款草稿。" /> : (
          <div className="table-wrap"><table className="tbl">
            <thead><tr><th>退款号（原退款号）</th><th>售后单</th><th>原付款人</th><th>金额</th><th>状态</th><th>查询次数</th><th>操作</th></tr></thead>
            <tbody>{shown.map((f) => (
              <tr key={f.id}>
                <td className="mono">{f.id}{f.adjustment_id && <div className="tiny">调整单 {f.adjustment_id}</div>}</td>
                <td><a onClick={() => nav(`/rma/${f.rma_id}`)} className="mono">{f.rma_id}</a></td>
                <td>{f.payer_user_id}</td>
                <td><b style={{ color: 'var(--red)' }}>{fen(f.amount_fen)}</b></td>
                <td><StatusBadge map={REFUND_STATUS_LABEL} code={f.status} /></td>
                <td>{f.query_count}</td>
                <td><div className="row gap-8">
                  {(f.status === 'DRAFT' || f.status === 'FAILED') && user?.role === 'finance' && (
                    <Button size="sm" variant="primary" onClick={() => { setPayTarget(f); setMode('SUCCESS') }}>发起支付</Button>
                  )}
                  {f.status === 'UNKNOWN' && user?.role === 'finance' && (
                    <Button size="sm" variant="warn" onClick={() => query(f)}>按号查询</Button>
                  )}
                  {f.status === 'UNKNOWN' && user?.role !== 'finance' && <Badge tone="orange">待财务查询</Badge>}
                  <Button size="sm" onClick={() => nav(`/rma/${f.rma_id}`)}>售后单</Button>
                </div></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>

      <Card title={`换货后退款 · 资金调整单（${moneyAdjs.length}）`}>
        {moneyAdjs.length === 0 ? <Empty text="暂无资金调整。顾客在换货已发后请求退钱时，会在此生成独立调整单，避免双履约。" /> : (
          <div className="table-wrap"><table className="tbl">
            <thead><tr><th>调整单</th><th>关联售后</th><th>金额</th><th>状态</th><th>申请人/审批</th><th>操作</th></tr></thead>
            <tbody>{moneyAdjs.map((a) => {
              const p = JSON.parse(a.payload || '{}')
              return (
                <tr key={a.id}>
                  <td className="mono">{a.id}</td>
                  <td><a onClick={() => nav(`/rma/${p.rma_id}`)} className="mono">{p.rma_id}</a></td>
                  <td><b>{fen(p.amount_fen)}</b></td>
                  <td><Badge tone={a.status === 'EXECUTED' ? 'green' : a.status === 'APPROVED' ? 'blue' : a.status === 'REJECTED' ? 'red' : 'amber'}>
                    {({ PROPOSED: '待客服另核', APPROVED: '已批准待付款', REJECTED: '已驳回', EXECUTED: '已付款执行', BLOCKED: '已拦截' } as any)[a.status]}</Badge></td>
                  <td className="tiny">{a.proposer_id} → {a.approver_id || '—'}</td>
                  <td><div className="row gap-8">
                    {a.status === 'PROPOSED' && canReview && <><Button size="sm" variant="primary" onClick={() => reviewAdj(a, 'APPROVE')}>核批</Button><Button size="sm" variant="danger" onClick={() => reviewAdj(a, 'REJECT')}>驳回</Button></>}
                    {a.status === 'APPROVED' && canExecute && <Button size="sm" variant="success" onClick={() => execAdj(a)}>执行调整付款</Button>}
                    {a.result && a.status === 'EXECUTED' && <span className="tiny mono">{JSON.parse(a.result).refund_id}</span>}
                  </div></td>
                </tr>
              )
            })}</tbody>
          </table></div>
        )}
        <p className="tiny mt-8">角色提示：资金调整需客服（cs01/admin）审批、财务（fin01/admin）执行；可切换账号或直接用 admin 完成全流程。</p>
      </Card>

      <Card title={`库存类调整单（再上架 / 更正 / 误计拦截）（${invAdjs.length}）`} className="mb-0">
        {invAdjs.length === 0 ? <Empty text="暂无库存调整。误计销售库存的拦截演示见「演练中心 → 换货原物被误计销售库存」。" /> : (
          <div className="table-wrap"><table className="tbl">
            <thead><tr><th>调整单</th><th>类型</th><th>载荷</th><th>状态</th><th>操作</th></tr></thead>
            <tbody>{invAdjs.map((a) => (
              <tr key={a.id}>
                <td className="mono">{a.id}</td>
                <td><Badge tone="violet">{a.kind}</Badge></td>
                <td className="tiny mono" style={{ maxWidth: 360 }}>{a.payload}</td>
                <td><Badge tone={a.status === 'EXECUTED' ? 'green' : a.status === 'APPROVED' ? 'blue' : a.status === 'BLOCKED' ? 'red' : 'amber'}>{a.status}</Badge></td>
                <td><div className="row gap-8">
                  {a.status === 'PROPOSED' && canReview && <Button size="sm" variant="primary" onClick={() => reviewAdj(a, 'APPROVE')}>批准</Button>}
                  {a.status === 'APPROVED' && canExecute && <Button size="sm" variant="success" onClick={() => execAdj(a)}>执行</Button>}
                </div></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Card>

      <Modal open={!!payTarget} title={`发起退款 · ${payTarget?.id || ''}`} onClose={() => setPayTarget(null)}>
        {payTarget && (
          <>
            <div className="notice notice-info">退款金额 <b>{fen(payTarget.amount_fen)}</b>，收款方为原付款人 {payTarget.payer_user_id}（本地演练支付网关，不接真实银行）。</div>
            <Field label="演练支付回执模式">
              <select value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="SUCCESS">正常回执（立即成功并记钱账）</option>
                <option value="LOST">回执丢失（网关已处理，退款置 UNKNOWN，只能按原号查询）</option>
                <option value="FAILED">明确失败（可再次发起）</option>
              </select>
            </Field>
            <div className="row right">
              <Button onClick={() => setPayTarget(null)}>取消</Button>
              <Button variant="primary" disabled={busy} onClick={submitPay}>确认发起</Button>
            </div>
          </>
        )}
      </Modal>
    </>
  )
}
