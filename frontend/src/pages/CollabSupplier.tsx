import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fmtTime, GRANT_STATUS_LABEL, QUESTION_STATUS_LABEL } from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, Loading, StatusBadge } from '../components/ui'

export default function CollabSupplier() {
  const { user } = useAuth()
  const nav = useNavigate()
  const [grants, setGrants] = useState<any[]>([])
  const [questions, setQuestions] = useState<any[]>([])
  const [view, setView] = useState<any | null>(null)
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [g, q] = await Promise.all([api.supplierGrants(), api.supplierQuestions()])
      setGrants(g); setQuestions(q)
    } catch (e: any) { setErr(e.message) } finally { setLoading(false) }
  }, [])
  useEffect(() => { load() }, [load])

  const openView = async (rmaId: string) => {
    setErr('')
    try { setView(await api.supplierRmaView(rmaId)) } catch (e: any) { setErr(e.message) }
  }

  if (loading) return <Loading />

  return (
    <>
      <div className="page-head">
        <h1>供应商限域工作台 · {user?.name}</h1>
        <p>
          本地模拟供应商账号，不对接真实客服或邮件。你只能看到被授权的具体售后单、具体件与字段；
          只核产品事实、给处理建议、请求补证。<b>退换批准、退款收款人、支付触发始终归商家</b>，你的技术答复与金额建议不构成退款承诺。
        </p>
      </div>

      {err && <div className="error-box">{err}（越权尝试已写入商家审计日志）</div>}

      <div className="stat-grid" style={{ gridTemplateColumns: 'repeat(3,1fr)' }}>
        <div className="stat tone-blue"><div className="num">{grants.length}</div><div className="lbl">我的授权单</div></div>
        <div className="stat tone-violet"><div className="num">{questions.filter((q) => !['CLOSED'].includes(q.status)).length}</div><div className="lbl">未决问题</div></div>
        <div className="stat tone-red"><div className="num">{grants.filter((g) => g.status === 'REVOKED').length}</div><div className="lbl">已冻结授权</div></div>
      </div>

      <Card title="我的授权单（仅本账号被授权范围）">
        {grants.length === 0 ? <Empty text="当前没有任何授权。无授权的售后单你无法查看（试取会被 403 并留痕）。" /> : (
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr><th>授权单</th><th>售后单</th><th>模式</th><th>范围</th><th>状态</th><th></th></tr></thead>
              <tbody>
                {grants.map((g) => (
                  <tr key={g.id}>
                    <td className="mono tiny">{g.id}</td>
                    <td className="mono">{g.rma_id}</td>
                    <td>{g.mode === 'RELAY' ? '中转' : '直答'}</td>
                    <td className="tiny">{g.rma_item_ids.length} 件 / {g.allowed_fields.join('、')}</td>
                    <td><StatusBadge map={GRANT_STATUS_LABEL} code={g.status} /></td>
                    <td><Button size="sm" onClick={() => openView(g.rma_id)}>限域视图</Button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="待处理问题（中转题仅在商家转交后出现）" className="mb-0">
        {questions.length === 0 ? <Empty text="暂无问题" /> : (
          <div className="table-wrap">
            <table className="tbl">
              <thead><tr><th>问题</th><th>售后单</th><th>标题</th><th>状态</th><th>换件复核</th><th></th></tr></thead>
              <tbody>
                {questions.map((q) => (
                  <tr key={q.id}>
                    <td className="mono tiny">{q.id}</td>
                    <td className="mono tiny">{q.rma_id}</td>
                    <td>{q.title}<div className="tiny">建题 {fmtTime(q.created_at)}</div></td>
                    <td><StatusBadge map={QUESTION_STATUS_LABEL} code={q.status} /></td>
                    <td>{q.recheck_required ? <Badge tone="amber">须按新物复核</Badge> : '—'}{q.handback && <div className="tiny" style={{ color: 'var(--red)' }}>{q.handback}</div>}</td>
                    <td>
                      {q.grant_status === 'ACTIVE'
                        ? <Button size="sm" variant="primary" onClick={() => nav(`/collab/grant/${q.grant_id}`)}>去处理</Button>
                        : <Button size="sm" onClick={() => nav(`/collab/grant/${q.grant_id}`)}>查看冻结历史</Button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {view && (
        <Card title={`限域视图 · ${view.rma_id}（${view.frozen ? '已冻结' : '有效'}）`} extra={<Button size="sm" onClick={() => setView(null)}>关闭</Button>}>
          <div className="notice notice-info">
            身份：{view.identity}。本视图按授权投影：可见字段 {view.scope.fields.join('、')}；
            以下信息被屏蔽：{view.redacted_fields.join('、')}。
          </div>
          {view.frozen && <div className="notice notice-red">该售后单的授权已全部撤权/终止：你只能看到撤权时点之前的材料与回复，新材料、新答不可见，未决问题已交回商家。</div>}
          <div className="grid grid-2">
            <div>
              <div className="section-title">授权件（{view.items?.length || 0}）</div>
              {(view.items || []).map((i: any) => (
                <div key={i.id} className="check-row"><span className="mono tiny">{i.unit_no} · {i.sku_key}</span><Badge tone="blue">{i.inspect_status}</Badge></div>
              ))}
              {view.reason && <div className="mt-8"><div className="section-title">故障现象（授权）</div><div className="tiny">{view.reason}</div></div>}
            </div>
            <div>
              <div className="section-title">授权下的问题/会话（撤权后新材料已隐藏）</div>
              {(view.questions || []).map((q: any) => (
                <div key={q.id} className="check-row">
                  <span className="mono tiny">{q.id}</span>
                  <div style={{ flex: 1 }}>
                    {q.title} <StatusBadge map={QUESTION_STATUS_LABEL} code={q.status} />
                    <div className="tiny">{q.messages.length} 条消息 · {q.attachments.length} 个附件{q.grant_mode === 'RELAY' ? ' · 中转' : ' · 直答'}</div>
                  </div>
                  <Button size="sm" onClick={() => nav(`/collab/grant/${q.grant_id}`)}>打开</Button>
                </div>
              ))}
            </div>
          </div>
        </Card>
      )}
    </>
  )
}
