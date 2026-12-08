import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fen, fmtTime } from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, Loading, useToast } from '../components/ui'

const EMOJI: Record<string, string> = {
  'P-EP': '🎧', 'P-KB': '⌨️', 'P-MC': '🖱️', 'SCN': '📦',
}
function emojiOf(sku: string) {
  const k = Object.keys(EMOJI).find((p) => sku.startsWith(p))
  return EMOJI[k || ''] || '📦'
}

export default function Shop() {
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const [skus, setSkus] = useState<any[]>([])
  const [orders, setOrders] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [buying, setBuying] = useState('')

  const load = () => Promise.all([api.skus(), api.orders()]).then(([s, o]) => { setSkus(s); setOrders(o) }).finally(() => setLoading(false))
  useEffect(() => { load() }, [])

  const buy = async (sku: any) => {
    setBuying(sku.sku_key)
    try {
      const r = await api.purchase(sku.sku_key, 1)
      if (r.allocated) toast('success', `购买成功：${sku.spec_name} 已本地演练交付（订单 ${r.order_id}）`)
      else toast('info', `当前可售为 0，订单 ${r.order_id} 已进入等待队列，库存释放/补货后按序交付`)
      await load()
    } catch (e: any) {
      toast('error', e.message)
    } finally {
      setBuying('')
    }
  }

  return (
    <>
      <div className="page-head">
        <h1>商城与我的订单</h1>
        <p>商品按「型号 + 规格」精确管理库存；下单支付与交付均为本地演练。已完成交付订单的每个具体件都可发起售后。</p>
      </div>

      <Card title="商品目录（可售 = 在库 − 换货预留）">
        {loading ? <Loading /> : (
          <div className="sku-grid">
            {skus.map((s) => (
              <div key={s.sku_key} className="sku-card">
                <div className="sku-thumb">{emojiOf(s.sku_key)}</div>
                <div className="sku-body">
                  <div className="sku-title">{s.title}</div>
                  <div className="sku-spec">{s.model} · {s.spec_name}</div>
                  <div className="sku-price">{fen(s.list_price_fen)}</div>
                  <div className="sku-stock">
                    在库 {s.stock_on_hand} · 预留 {s.stock_reserved} · 隔离 {s.stock_quarantine} ·
                    可售 <b style={{ color: s.available > 0 ? 'var(--green)' : 'var(--red)' }}>{s.available}</b>
                  </div>
                </div>
                <div className="sku-foot">
                  <span className="tiny mono">{s.sku_key}</span>
                  <Button size="sm" variant="primary" disabled={buying === s.sku_key || user?.role !== 'customer' && user?.role !== 'admin'}
                    onClick={() => buy(s)}>
                    {buying === s.sku_key ? '提交中…' : s.available > 0 ? '立即购买' : '缺货·排队购买'}
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
        {user?.role !== 'customer' && user?.role !== 'admin' && (
          <p className="tiny mt-12">当前为 {user?.role} 角色，购买按钮已禁用；可用 lin 顾客账号体验下单。</p>
        )}
      </Card>

      <Card title={user?.role === 'customer' ? '我的订单（含具体件与交付状态）' : '全部订单（工作台视角）'} className="mb-0">
        {loading ? <Loading /> : orders.length === 0 ? <Empty text="暂无订单" /> : (
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr><th>订单</th><th>下单/交付</th><th>状态</th><th>商品行（规格 · 实付单价 · 已交付）</th><th>具体件</th><th></th></tr></thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.id}>
                    <td className="mono">{o.id}<div className="tiny">付款人 {o.payer_user_id} · {fen(o.total_fen)}</div></td>
                    <td className="tiny">下单 {fmtTime(o.created_at)}<br />交付 {o.delivered_at ? fmtTime(o.delivered_at) : <span style={{ color: 'var(--red)' }}>未知（需补证）</span>}</td>
                    <td><Badge tone={o.status === 'DELIVERED' ? 'green' : o.status === 'WAIT_STOCK' ? 'amber' : 'blue'}>
                      {({ DELIVERED: '已交付', WAIT_STOCK: '等待库存', PAID: '已付款' } as any)[o.status] || o.status}</Badge></td>
                    <td>
                      {o.lines?.map((l: any) => (
                        <div key={l.id} style={{ marginBottom: 4 }}>
                          {l.product_title} · <b>{l.spec_name}</b><br />
                          <span className="tiny">{fen(l.unit_price_fen)} × {l.qty} · 已交付 {l.delivered_qty}</span>
                        </div>
                      ))}
                    </td>
                    <td>
                      {o.units?.map((u: any) => (
                        <div key={u.id} className="tiny mono" style={{ marginBottom: 2 }}>
                          {u.unit_no}
                          {u.status === 'IN_RMA' ? <Badge tone="orange">占用中 {u.current_rma_id}</Badge>
                            : u.status === 'RETURNED_QUARANTINE' ? <Badge tone="violet">已退回保管</Badge> : <Badge tone="gray">可售后</Badge>}
                        </div>
                      ))}
                    </td>
                    <td>
                      {user?.role === 'customer' && o.status === 'DELIVERED' && (
                        <Button size="sm" variant="primary" onClick={() => nav(`/apply?order=${o.id}`)}>申请售后</Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  )
}
