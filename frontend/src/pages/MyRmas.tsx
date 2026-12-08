import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, fmtTime, RMA_STATUS_LABEL } from '../api'
import { Badge, Button, Card, Empty, Loading, StatusBadge } from '../components/ui'
import { useAuth } from '../auth'

const TABS = [
  { key: '', label: '全部' },
  { key: 'OPEN', label: '处理中' },
  { key: 'COMPLETED', label: '已办结' },
  { key: 'CANCELLED', label: '已撤销/驳回' },
]

const OPEN_STATES = ['SUBMITTED', 'NEED_PROOF', 'AWAIT_RETURN', 'RETURN_IN_TRANSIT', 'RETURN_ARRIVED',
  'DISPUTE_REVIEW', 'REPLACEMENT_READY', 'REPLACEMENT_SHIPPED', 'WAIT_REPLACEMENT_STOCK', 'REFUND_PENDING']
const CLOSED_STATES = ['COMPLETED', 'CANCELLED', 'CS_REJECTED', 'DISPUTE_RESOLVED']

export default function MyRmas() {
  const { user } = useAuth()
  const nav = useNavigate()
  const [rmas, setRmas] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [tab, setTab] = useState('')

  const load = () => api.rmas().then(setRmas).finally(() => setLoading(false))
  useEffect(() => { load() }, [])

  const shown = rmas.filter((r) => {
    if (tab === 'OPEN') return OPEN_STATES.includes(r.status)
    if (tab === 'COMPLETED') return r.status === 'COMPLETED'
    if (tab === 'CANCELLED') return CLOSED_STATES.includes(r.status) && r.status !== 'COMPLETED'
    return true
  })

  return (
    <>
      <div className="page-head spread">
        <div>
          <h1>我的售后</h1>
          <p>从已完成交付订单的具体件发起退货退款或同款同价换货；同一具体件不会同时占用两张未结束申请。</p>
        </div>
        {user?.role === 'customer' && <Button variant="primary" onClick={() => nav('/apply')}>＋ 发起售后申请</Button>}
      </div>

      <div className="tabs">
        {TABS.map((t) => <button key={t.key} className={`tab ${tab === t.key ? 'active' : ''}`} onClick={() => setTab(t.key)}>{t.label}</button>)}
      </div>

      <Card className="mb-0">
        {loading ? <Loading /> : shown.length === 0 ? <Empty text="暂无售后单。可到「商城/订单」对已交付的具体件发起申请。" /> : (
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr><th>售后单号</th><th>类型</th><th>状态</th><th>订单</th><th>件数</th><th>更新时间</th><th></th></tr></thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.id} className="clickable" onClick={() => nav(`/rma/${r.id}`)}>
                    <td className="mono">{r.id}</td>
                    <td>{r.type === 'EXCHANGE' ? <Badge tone="violet">同款换货</Badge> : <Badge tone="blue">退货退款</Badge>}
                      {r.converted_to_refund ? <div className="tiny mt-8">已改退款</div> : null}</td>
                    <td><StatusBadge map={RMA_STATUS_LABEL} code={r.status} /></td>
                    <td className="mono tiny">{r.order_id}</td>
                    <td>{r.item_count}</td>
                    <td className="tiny">{fmtTime(r.updated_at)}</td>
                    <td onClick={(e) => e.stopPropagation()}><Link to={`/rma/${r.id}`}><Button size="sm">查看/处理</Button></Link></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <p className="tiny mt-12">提示：角色账号（客服/仓管/财务/补发）可在各自工作台看到全部售后单，也可直接打开单号详情处理。</p>
    </>
  )
}
