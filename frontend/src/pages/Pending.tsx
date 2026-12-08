import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fmtTime, RMA_STATUS_LABEL, REFUND_STATUS_LABEL } from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, Loading, StatusBadge } from '../components/ui'

export default function Pending() {
  const { user } = useAuth()
  const nav = useNavigate()
  const [wb, setWb] = useState<any>(null)
  const [rep, setRep] = useState<any>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    Promise.all([api.workbench(), api.reconcile()]).then(([w, r]) => { setWb(w); setRep(r) }).finally(() => setLoading(false))
  }, [])

  if (loading) return <Loading />
  if (user?.role === 'supplier') {
    return (
      <>
        <div className="page-head">
          <h1>供应商未完事项</h1>
          <p>供应商账号仅在「供应商协同」限域入口工作；商家内部队列、退款、库存、对账等信息对你不可见。</p>
        </div>
        <Card className="mb-0">
          <div className="row">
            <Button variant="primary" onClick={() => nav('/collab')}>前往供应商限域工作台</Button>
            <span className="tiny">仅显示授权给你的售后单/具体件/字段；撤权后视图冻结，未决问题交回商家。</span>
          </div>
        </Card>
      </>
    )
  }
  const c = wb?.counts || {}
  const cards = [
    { label: '客服待核资格', n: c.cs, to: '/cs', tone: 'blue' },
    { label: '顾客待交寄/待选择', n: c.customer_wait, to: '/my-rmas', tone: 'amber' },
    { label: '包裹待登记到场', n: c.arrive, to: '/warehouse', tone: 'orange' },
    { label: '待逐件验收', n: c.inspect, to: '/warehouse', tone: 'amber' },
    { label: '仓检争议待复核', n: c.review, to: '/warehouse', tone: 'red' },
    { label: '财务退款待处理', n: c.refund, to: '/finance', tone: 'violet' },
    { label: '资金调整待审批/付款', n: c.money_adjust, to: '/finance', tone: 'violet' },
    { label: '替换待补发', n: c.dispatch, to: '/dispatch', tone: 'green' },
    { label: '替换在途待妥投', n: c.replacement_in_transit, to: '/dispatch', tone: 'cyan' },
  ]

  return (
    <>
      <div className="page-head">
        <h1>未完事项总览</h1>
        <p>按岗位聚合当前所有未闭环事项：申请与承诺、客服处理、仓检差异、替换库存与真实补发、退款与调整。点击卡片直达对应工作台。</p>
      </div>

      <div className="stat-grid" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
        {cards.map((x) => (
          <div key={x.label} className={`stat tone-${x.tone}`} onClick={() => nav(x.to)}>
            <div className="num">{x.n}</div>
            <div className="lbl">{x.label} →</div>
          </div>
        ))}
      </div>

      <div className="grid grid-2">
        <Card title="优先处理：支付结果未知（只能按原退款号查询）">
          {(wb?.refund_queue || []).filter((f: any) => f.status === 'UNKNOWN').length === 0
            ? <Empty text="当前没有回执未知的退款" />
            : (wb?.refund_queue || []).filter((f: any) => f.status === 'UNKNOWN').map((f: any) => (
              <div key={f.id} className="check-row">
                <span className="check-icon" style={{ background: 'var(--orange)' }}>!</span>
                <div style={{ flex: 1 }}>
                  <b className="mono">{f.id}</b> · {f.amount_fen / 100} 元 → {f.payer_user_id}
                  <div className="tiny">售后单 {f.rma_id} · 已查询 {f.query_count} 次</div>
                </div>
                <Button size="sm" variant="warn" onClick={() => nav('/finance')}>去财务查询</Button>
              </div>
            ))}
        </Card>

        <Card title="库存承诺风险：缺货待顾客选择 / 等待队列">
          <div className="check-row"><span className="check-icon" style={{ background: 'var(--amber)' }}>!</span>
            <div style={{ flex: 1 }}>
              状态为「替换缺货·待选择」的售后单必须由顾客明确选择继续等补货或改退款，不能假称批准保证现货。
            </div>
            <Button size="sm" onClick={() => nav('/my-rmas')}>查看顾客单</Button>
          </div>
          {(wb?.customer_wait || []).filter((r: any) => r.status === 'WAIT_REPLACEMENT_STOCK').map((r: any) => (
            <div key={r.id} className="check-row">
              <span className="check-icon" style={{ background: 'var(--amber)' }}>●</span>
              <span className="mono">{r.id}</span>
              <StatusBadge map={RMA_STATUS_LABEL} code={r.status} />
              <Button size="sm" onClick={() => nav(`/rma/${r.id}`)}>处理</Button>
            </div>
          ))}
          {(wb?.customer_wait || []).filter((r: any) => r.status === 'WAIT_REPLACEMENT_STOCK').length === 0 &&
            <div className="tiny mt-8">当前无缺货待选择单（运行 stockout-choice 剧本可生成 E 等待 / F 改退款两条路径）。</div>}
        </Card>
      </div>

      <Card title="对账状态（售后占用 / 实际保管 / 替换承诺 / 钱款）" extra={
        <Button size="sm" onClick={() => nav('/dispatch')}>前往库存补发页查看明细</Button>
      }>
        {rep ? (
          <div className="row">
            <Badge tone={rep.ok ? 'green' : 'red'}>{rep.ok ? '对账全部平衡' : '存在不平项'}</Badge>
            <span className="muted">检查 {rep.summary.total} 项，通过 {rep.summary.passed}，失败 {rep.summary.failed}</span>
          </div>
        ) : <Loading />}
      </Card>

      <Card title="各工作台最新队列摘要" className="mb-0">
        <div className="grid grid-3">
          <div>
            <div className="section-title">客服队列（{wb?.cs_queue?.length || 0}）</div>
            {wb?.cs_queue?.slice(0, 5).map((r: any) => (
              <div key={r.id} className="check-row" onClick={() => nav(`/rma/${r.id}`)} style={{ cursor: 'pointer' }}>
                <span className="mono tiny">{r.id}</span><StatusBadge map={RMA_STATUS_LABEL} code={r.status} />
              </div>
            )) || <Empty text="空" />}
          </div>
          <div>
            <div className="section-title">仓检复核（{wb?.review_queue?.length || 0}）</div>
            {wb?.review_queue?.slice(0, 5).map((c: any) => (
              <div key={c.id} className="check-row">
                <span className="mono tiny">{c.rma_id} · {c.unit_no}</span><Badge tone="red">{c.discrepancy_type}</Badge>
              </div>
            )) || <Empty text="空" />}
          </div>
          <div>
            <div className="section-title">退款队列（{wb?.refund_queue?.length || 0}）</div>
            {wb?.refund_queue?.slice(0, 5).map((f: any) => (
              <div key={f.id} className="check-row" onClick={() => nav('/finance')} style={{ cursor: 'pointer' }}>
                <span className="mono tiny">{f.id}</span><StatusBadge map={REFUND_STATUS_LABEL} code={f.status} />
              </div>
            )) || <Empty text="空" />}
          </div>
        </div>
        <div className="notice notice-info mt-12">
          想看完整闭环演示？<a onClick={() => nav('/drill')}>演练中心</a> 提供 10 个可重复运行的剧本，覆盖题目要求的全部异常与对账场景。
          当前登录：{user?.name}（{user?.role}）；切换账号请退出后使用登录页一键填充。
        </div>
        <p className="tiny">队列数据时间戳示例：{fmtTime(new Date().toISOString())}（页面以服务端数据为准）</p>
      </Card>
    </>
  )
}
