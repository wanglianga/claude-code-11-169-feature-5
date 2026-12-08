import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fmtTime, GRANT_STATUS_LABEL, COLLAB_MODE_LABEL } from '../api'
import { Badge, Button, Card, Empty, Loading, StatusBadge } from '../components/ui'
import { useToast } from '../components/ui'

export default function CollabCustomer() {
  const nav = useNavigate()
  const toast = useToast()
  const [grants, setGrants] = useState<any[]>([])
  const [loading, setLoading] = useState(true)

  const load = () => api.collabGrants().then(setGrants).finally(() => setLoading(false))
  useEffect(() => { load() }, [])

  const consent = async (id: string, agree: boolean) => {
    try {
      await api.consentGrant(id, agree)
      toast('success', agree ? '已同意：供应商仅能在列明范围内查看资料' : '已拒绝：供应商看不到任何资料')
      load()
    } catch (e: any) { toast('error', e.message) }
  }
  const revoke = async (id: string) => {
    const reason = prompt('撤权原因（未决问题将交回商家客服 u_chen，已有承诺不会因撤权清空）')
    if (!reason) return
    try { await api.revokeGrant(id, reason, 'u_chen'); toast('success', '已撤权，供应商即刻冻结'); load() }
    catch (e: any) { toast('error', e.message) }
  }

  if (loading) return <Loading />

  return (
    <>
      <div className="page-head">
        <h1>我的供应商协同授权</h1>
        <p>
          商家可就你的售后单发起厂家协同。授权按「具体售后单 + 具体件 + 字段」生效，你同意后供应商才能看到对应资料；
          你的收货地址、其他购买记录、付款号/原付款人/退款等私密信息不会因同一型号自动共享。
          你随时可以撤权，撤权后供应商不能再看新材料，未决问题交回商家，已有承诺不会被清空。
        </p>
      </div>

      <Card className="mb-0">
        {grants.length === 0 ? <Empty text="当前没有与你相关的供应商协同授权。" /> : (
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr><th>授权单</th><th>售后单</th><th>供应商</th><th>模式</th><th>披露范围</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                {grants.map((g) => (
                  <tr key={g.id}>
                    <td className="mono tiny">{g.id}</td>
                    <td className="mono"><a onClick={() => nav(`/rma/${g.rma_id}`)}>{g.rma_id}</a></td>
                    <td>{g.supplier?.name || g.supplier_user_id}</td>
                    <td className="tiny">{g.mode === 'RELAY' ? '商家窗口中转' : '限域直答（标供应商身份）'}</td>
                    <td>
                      <div className="tiny">{g.rma_item_ids.length} 个具体件：{g.allowed_fields.join('、')}</div>
                      <div className="tiny">{g.scope_summary}</div>
                    </td>
                    <td><StatusBadge map={GRANT_STATUS_LABEL} code={g.status} />
                      {g.consented_at && <div className="tiny">同意于 {fmtTime(g.consented_at)}</div>}
                    </td>
                    <td>
                      <div className="row gap-8">
                        <Button size="sm" onClick={() => nav(`/collab/grant/${g.id}`)}>查看/处理</Button>
                        {g.status === 'PENDING_CONSENT' && (
                          <>
                            <Button size="sm" variant="primary" onClick={() => consent(g.id, true)}>同意</Button>
                            <Button size="sm" variant="danger" onClick={() => consent(g.id, false)}>拒绝</Button>
                          </>
                        )}
                        {g.status === 'ACTIVE' && <Button size="sm" variant="danger" onClick={() => revoke(g.id)}>撤权</Button>}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <div className="notice notice-info mt-12">
        <Badge tone="violet">说明</Badge> 两种协作组织你均已在题目设定中知情同意：
        「{COLLAB_MODE_LABEL.RELAY}」；「{COLLAB_MODE_LABEL.DIRECT}」。直答模式下供应商每条对客消息都会标明其身份与权限边界，
        且 1 小时看到的只是产品回复，<b>不等于已获退款</b>；正式退换与退款决定仍由商家作出。
      </div>
    </>
  )
}
