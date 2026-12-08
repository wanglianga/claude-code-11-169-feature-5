import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fmtTime, RMA_STATUS_LABEL } from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, Field, Loading, Modal, StatusBadge, useToast } from '../components/ui'

export default function CsWorkspace() {
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const [wb, setWb] = useState<any>(null)
  const [all, setAll] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [target, setTarget] = useState<any | null>(null)
  const [decision, setDecision] = useState<'APPROVE' | 'REJECT'>('APPROVE')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)

  const load = () => Promise.all([api.workbench(), api.rmas()]).then(([w, r]) => { setWb(w); setAll(r) }).finally(() => setLoading(false))
  useEffect(() => { load() }, [])

  const openDecision = (r: any, d: 'APPROVE' | 'REJECT') => { setTarget(r); setDecision(d); setNote('') }
  const submit = async () => {
    if (!target) return
    setBusy(true)
    try {
      await api.csDecision(target.id, decision, note || (decision === 'APPROVE' ? '资格与约定核验通过' : '不符合售后条件'))
      toast('success', decision === 'APPROVE' ? '已批准；换货单已在同一事务尝试预留替换件' : '已驳回并解除具体件占用')
      setTarget(null)
      await load()
    } catch (e: any) {
      toast('error', e.message)
    } finally { setBusy(false) }
  }
  const requestProof = async (r: any) => {
    try {
      await api.csProofRequest(r.id, '交付日期未知，请补充物流签收/交付凭证')
      toast('success', '已要求顾客补证')
      await load()
    } catch (e: any) { toast('error', e.message) }
  }

  if (loading) return <Loading />
  const queue = wb?.cs_queue || []
  const needProof = queue.filter((r: any) => r.status === 'NEED_PROOF')
  const pending = queue.filter((r: any) => r.status === 'SUBMITTED')
  const recent = all.filter((r) => !['SUBMITTED', 'NEED_PROOF'].includes(r.status)).slice(0, 8)

  return (
    <>
      <div className="page-head">
        <h1>客服处理工作台</h1>
        <p>核资格与约定：30 日售后期限（虚构商家规则）、订单规格与实付、交付日期/补证、同一具体件占用。批准换货与库存预留同事务；客服不冒充实收。</p>
      </div>

      <div className="stat-grid">
        <div className="stat tone-blue"><div className="num">{pending.length}</div><div className="lbl">待核验申请</div></div>
        <div className="stat tone-amber"><div className="num">{needProof.length}</div><div className="lbl">待顾客补证</div></div>
        <div className="stat tone-violet"><div className="num">{wb?.counts?.customer_wait ?? 0}</div><div className="lbl">已批准·物流/选择中</div></div>
        <div className="stat tone-green"><div className="num">{all.filter((r) => r.status === 'COMPLETED').length}</div><div className="lbl">已办结（全量）</div></div>
      </div>

      <Card title={`待客服处理队列（${queue.length}）`}>
        {queue.length === 0 ? <Empty text="没有待处理的客服任务。可到演练中心运行剧本生成完整流程数据。" /> : (
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr><th>售后单</th><th>顾客/订单</th><th>类型</th><th>状态</th><th>交付日期</th><th>操作</th></tr></thead>
              <tbody>
                {queue.map((r: any) => (
                  <tr key={r.id}>
                    <td className="mono">{r.id}</td>
                    <td>{r.customer_id}<div className="tiny mono">{r.order_id}</div></td>
                    <td>{r.type === 'EXCHANGE' ? <Badge tone="violet">换货</Badge> : <Badge tone="blue">退款</Badge>}</td>
                    <td><StatusBadge map={RMA_STATUS_LABEL} code={r.status} /></td>
                    <td className="tiny">{r.delivery_known ? '已知' : <span style={{ color: 'var(--red)' }}>未知{r.proof_text ? '·已补证' : '·未补证'}</span>}</td>
                    <td>
                      <div className="row gap-8">
                        <Button size="sm" onClick={() => nav(`/rma/${r.id}`)}>详情</Button>
                        {r.status === 'SUBMITTED' && <Button size="sm" variant="warn" onClick={() => requestProof(r)}>要求补证</Button>}
                        <Button size="sm" variant="primary" onClick={() => openDecision(r, 'APPROVE')}>批准</Button>
                        <Button size="sm" variant="danger" onClick={() => openDecision(r, 'REJECT')}>驳回</Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="最近已处理售后单" className="mb-0">
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>售后单</th><th>类型</th><th>状态</th><th>客服</th><th>决定时间</th><th></th></tr></thead>
            <tbody>
              {recent.map((r) => (
                <tr key={r.id} className="clickable" onClick={() => nav(`/rma/${r.id}`)}>
                  <td className="mono">{r.id}</td>
                  <td>{r.type === 'EXCHANGE' ? '换货' : '退款'}</td>
                  <td><StatusBadge map={RMA_STATUS_LABEL} code={r.status} /></td>
                  <td className="tiny">{r.cs_actor_id || '—'}</td>
                  <td className="tiny">{fmtTime(r.cs_decided_at)}</td>
                  <td><Button size="sm">打开</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Modal open={!!target} title={`客服核验 · ${target?.id || ''}`} onClose={() => setTarget(null)}>
        {target && (
          <>
            <div className="notice notice-info">
              {target.type === 'EXCHANGE'
                ? '批准换货将在同一事务为每个合格申请件尝试预留精确同款替换库存；无现货时登记等待并明示，不构成现货承诺。'
                : '批准退货退款后等待顾客寄回；退款金额在逐件验收后按合格件原实付生成。'}
            </div>
            <Field label="核验备注（资格 / 30日期限 / 规格 / 补证）">
              <textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="填写核验结论与约定" />
            </Field>
            <div className="row right">
              <Button onClick={() => setTarget(null)}>取消</Button>
              <Button variant={decision === 'APPROVE' ? 'primary' : 'danger'} disabled={busy} onClick={submit}>
                确认{decision === 'APPROVE' ? '批准' : '驳回'}
              </Button>
            </div>
          </>
        )}
      </Modal>
      {user?.role === 'admin' && <p className="tiny mt-12">当前以管理员身份操作，拥有全部角色权限；职责分离校验（如争议复核非原经办）仍由后端强制执行。</p>}
    </>
  )
}
