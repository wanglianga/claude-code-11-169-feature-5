import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  api, fen, fmtTime, GRANT_STATUS_LABEL, COLLAB_MODE_LABEL, QUESTION_STATUS_LABEL, SUPPLIER_ACTION_KIND_LABEL,
} from '../api'
import { Badge, Button, Card, Empty, Field, Loading, Modal, StatusBadge, useToast } from '../components/ui'

type Tab = 'grants' | 'workbench' | 'metrics'

export default function CollabMerchant() {
  const toast = useToast()
  const nav = useNavigate()
  const [tab, setTab] = useState<Tab>('grants')
  const [grants, setGrants] = useState<any[]>([])
  const [wb, setWb] = useState<any>(null)
  const [metrics, setMetrics] = useState<any>(null)
  const [logs, setLogs] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [createOpen, setCreateOpen] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [g, w, m, l] = await Promise.all([
        api.collabGrants(), api.collabWorkbench(), api.collabMetrics(), api.collabAccessLogs(),
      ])
      setGrants(g); setWb(w); setMetrics(m); setLogs(l)
    } catch (e: any) {
      toast('error', e.message)
    } finally { setLoading(false) }
  }, [toast])
  useEffect(() => { load() }, [load])

  if (loading) return <Loading />

  return (
    <>
      <div className="page-head spread">
        <div>
          <h1>供应商协同 · 商家窗口</h1>
          <p>
            商家保持售后责任主体：从基础售后单按「具体单 + 具体件 + 字段」发起授权，顾客同意后供应商才可见资料。
            中转模式由你转交并复核后才对客；直答模式供应商标明身份直答，你仍可看待决、接回并对承诺冲突作正式决定。
            供应商无权批准退换、修改退款收款人或触发支付。
          </p>
        </div>
        <Button variant="primary" onClick={() => setCreateOpen(true)}>＋ 发起供应商授权</Button>
      </div>

      <div className="tabs">
        <button className={`tab ${tab === 'grants' ? 'active' : ''}`} onClick={() => setTab('grants')}>授权单与问题（{grants.length}）</button>
        <button className={`tab ${tab === 'workbench' ? 'active' : ''}`} onClick={() => setTab('workbench')}>待决工作台</button>
        <button className={`tab ${tab === 'metrics' ? 'active' : ''}`} onClick={() => setTab('metrics')}>计时/转述/披露与审计</button>
      </div>

      {tab === 'grants' && (
        <Card className="mb-0">
          {grants.length === 0 ? <Empty text="暂无协同授权。点击右上角从一张售后单发起。" /> : (
            <div className="table-wrap">
              <table className="tbl">
                <thead><tr><th>授权单</th><th>售后单</th><th>供应商/模式</th><th>范围（件/字段）</th><th>状态</th><th>接回人</th><th></th></tr></thead>
                <tbody>
                  {grants.map((g) => (
                    <tr key={g.id}>
                      <td className="mono">{g.id}</td>
                      <td className="mono"><a onClick={() => nav(`/rma/${g.rma_id}`)}>{g.rma_id}</a></td>
                      <td>{g.supplier?.name || g.supplier_user_id}<div className="tiny">{COLLAB_MODE_LABEL[g.mode]?.split('（')[0] || g.mode}</div></td>
                      <td><div className="tiny">{g.rma_item_ids.length} 个具体件</div><div className="tiny">{g.allowed_fields.join('、')}</div></td>
                      <td><StatusBadge map={GRANT_STATUS_LABEL} code={g.status} /></td>
                      <td className="tiny">{g.handback_user_id}</td>
                      <td><Button size="sm" onClick={() => nav(`/collab/grant/${g.id}`)}>处理</Button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {tab === 'workbench' && (
        <div className="grid grid-2">
          <Card title={`待顾客同意授权（${wb?.counts?.pending_consent || 0}）`}>
            {(wb?.pending_consent || []).length === 0 ? <Empty text="无" /> : wb.pending_consent.map((g: any) => (
              <div key={g.id} className="check-row">
                <span className="check-icon" style={{ background: 'var(--amber)' }}>!</span>
                <div style={{ flex: 1 }} className="mono tiny">{g.id} · {g.rma_id} · {g.supplier_user_id}</div>
                <Button size="sm" onClick={() => nav(`/collab/grant/${g.id}`)}>查看</Button>
              </div>
            ))}
          </Card>
          <Card title={`供应商已答·待你复核（${wb?.counts?.awaiting_review || 0}）`}>
            {(wb?.awaiting_review || []).length === 0 ? <Empty text="无" /> : wb.awaiting_review.map((q: any) => (
              <div key={q.id} className="check-row">
                <span className="check-icon" style={{ background: 'var(--violet)' }}>●</span>
                <div style={{ flex: 1 }}><b className="mono tiny">{q.id}</b><div className="tiny">{q.title}（{q.mode === 'RELAY' ? '中转' : '直答'}）</div></div>
                <Button size="sm" variant="primary" onClick={() => nav(`/collab/grant/${q.grant_id}`)}>复核回复</Button>
              </div>
            ))}
          </Card>
          <Card title={`撤权接回队列（${wb?.counts?.handback || 0}）`}>
            {(wb?.handback_queue || []).length === 0 ? <Empty text="无" /> : wb.handback_queue.map((q: any) => (
              <div key={q.id} className="notice notice-red">
                <b className="mono">{q.id}</b> 因「{q.revoke_reason}」撤权，未决问题已交回接收人 <b>{q.handback_user_id}</b>，商家必须继续处理。
                <div className="mt-8"><Button size="sm" variant="danger" onClick={() => nav(`/collab/grant/${q.grant_id}`)}>立即接回处理</Button></div>
              </div>
            ))}
          </Card>
          <Card title={`承诺冲突决定记录（${wb?.counts?.conflicts || 0}）`}>
            {(wb?.conflict_decisions || []).length === 0 ? <Empty text="暂无冲突（如供应商建议100、商家规则50 的场景）" /> : wb.conflict_decisions.map((d: any) => (
              <div key={d.id} className="check-row">
                <span className="check-icon" style={{ background: 'var(--red)' }}>≠</span>
                <div style={{ flex: 1 }}>
                  <b className="mono tiny">{d.id}</b>
                  <div className="tiny">供应商建议 {fen(d.supplier_suggested_fen)} ｜ 商家规则 {fen(d.merchant_rule_fen)} ｜ 正式 {fen(d.final_refund_fen)}</div>
                </div>
                <Badge tone="orange">{d.final_decision}</Badge>
              </div>
            ))}
          </Card>
        </div>
      )}

      {tab === 'metrics' && (
        <>
          <Card title="回复等待 / 转述次数 / 材料披露（按推进时钟与实际任务记录统计，不预写结论）">
            {metrics && (
              <>
                <div className="stat-grid" style={{ gridTemplateColumns: 'repeat(4,1fr)' }}>
                  <div className="stat tone-blue"><div className="num">{metrics.totals.questions}</div><div className="lbl">协同问题总数</div></div>
                  <div className="stat tone-violet"><div className="num">{metrics.totals.relay_questions}/{metrics.totals.direct_questions}</div><div className="lbl">中转/直答</div></div>
                  <div className="stat tone-amber"><div className="num">{metrics.totals.relay_transfers_total}</div><div className="lbl">商家转述总次数</div></div>
                  <div className="stat tone-cyan"><div className="num">{metrics.totals.material_disclosures_total}/{metrics.totals.attachments_total}</div><div className="lbl">材料披露/附件</div></div>
                </div>
                <div className="table-wrap">
                  <table className="tbl">
                    <thead><tr><th>问题</th><th>模式</th><th>状态</th><th>顾客等待(小时)</th><th>SLA(中转3h/直答1h)</th><th>转述</th><th>披露</th><th>换件复核</th></tr></thead>
                    <tbody>
                      {metrics.questions.map((q: any) => (
                        <tr key={q.question_id}>
                          <td className="mono tiny">{q.question_id}</td>
                          <td>{q.mode === 'RELAY' ? '中转' : '直答'}</td>
                          <td><StatusBadge map={QUESTION_STATUS_LABEL} code={q.status} /></td>
                          <td>{q.customer_formal_wait_hours ?? q.customer_direct_reply_hours ?? '—'}</td>
                          <td>{q.within_sla === undefined ? '—' : q.within_sla ? <Badge tone="green">达标</Badge> : <Badge tone="red">超时（商家迟到，仍须处理）</Badge>}</td>
                          <td>{q.relay_transfers}</td>
                          <td>{q.material_disclosures} 次 / {q.attachments} 附件</td>
                          <td>{q.recheck_required ? <Badge tone="amber">待复核</Badge> : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </Card>
          <Card title="限域访问审计（含试取其他单/附件/导出被拒记录）" className="mb-0">
            <div className="table-wrap">
              <table className="tbl">
                <thead><tr><th>时间</th><th>账号</th><th>动作</th><th>对象</th><th>结果</th><th>原因</th></tr></thead>
                <tbody>
                  {logs.slice(0, 60).map((l) => (
                    <tr key={l.id}>
                      <td className="tiny">{fmtTime(l.ts)}</td>
                      <td className="mono tiny">{l.actor_id}</td>
                      <td className="tiny">{l.action}</td>
                      <td className="tiny">{l.target_type}:{l.target_id || '—'}</td>
                      <td>{l.granted ? <Badge tone="green">放行</Badge> : <Badge tone="red">拒绝</Badge>}</td>
                      <td className="tiny">{l.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      <GrantCreateModal open={createOpen} onClose={() => setCreateOpen(false)} onCreated={load} />
    </>
  )
}

function GrantCreateModal({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: () => void }) {
  const toast = useToast()
  const [rmas, setRmas] = useState<any[]>([])
  const [suppliers, setSuppliers] = useState<any[]>([])
  const [catalog, setCatalog] = useState<any>(null)
  const [rmaId, setRmaId] = useState('')
  const [rmaDetail, setRmaDetail] = useState<any | null>(null)
  const [supplierId, setSupplierId] = useState('')
  const [mode, setMode] = useState<'RELAY' | 'DIRECT'>('RELAY')
  const [itemIds, setItemIds] = useState<string[]>([])
  const [fields, setFields] = useState<string[]>([])
  const [scope, setScope] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!open) return
    Promise.all([api.rmas(), api.collabSuppliers(), api.collabFieldCatalog()]).then(([r, s, c]) => {
      setRmas(r.filter((x) => !['CANCELLED', 'CS_REJECTED'].includes(x.status)))
      setSuppliers(s); setCatalog(c); setFields(c.default_fields)
    })
  }, [open])
  useEffect(() => {
    if (!rmaId) { setRmaDetail(null); return }
    api.rma(rmaId).then(setRmaDetail).catch(() => setRmaDetail(null))
  }, [rmaId])

  const toggle = (v: string, list: string[], setList: (x: string[]) => void) =>
    setList(list.includes(v) ? list.filter((x) => x !== v) : [...list, v])

  const submit = async () => {
    if (!rmaId || !supplierId || itemIds.length === 0 || fields.length === 0) {
      toast('error', '请选择售后单、供应商、至少一个具体件与授权字段')
      return
    }
    setBusy(true)
    try {
      await api.createGrant({
        rma_id: rmaId, supplier_user_id: supplierId, mode, rma_item_ids: itemIds,
        allowed_fields: fields, scope_summary: scope || `仅 ${rmaId} 勾选件与字段，限域可见`,
        handback_user_id: 'u_chen',
      })
      toast('success', '授权已发起，等待顾客同意；同意前供应商看不到任何资料')
      onClose(); onCreated()
    } catch (e: any) {
      toast('error', e.message)
    } finally { setBusy(false) }
  }

  return (
    <Modal open={open} title="发起供应商限域授权" onClose={onClose} wide>
      <div className="notice notice-warn">
        授权只对所选售后单、具体件、字段生效。顾客地址、其他购买记录、付款号/原付款人/退款等私密证据禁止共享；
        撤权后供应商即刻冻结，未决问题自动交回接收人 u_chen（客服陈静）。
      </div>
      <Field label="基础售后单" required>
        <select value={rmaId} onChange={(e) => { setRmaId(e.target.value); setItemIds([]) }}>
          <option value="">请选择…</option>
          {rmas.map((r) => <option key={r.id} value={r.id}>{r.id} · {r.type} · {r.status}</option>)}
        </select>
      </Field>
      <Field label="供应商（本地模拟账号）" required>
        <select value={supplierId} onChange={(e) => setSupplierId(e.target.value)}>
          <option value="">请选择…</option>
          {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}（{s.username}）</option>)}
        </select>
      </Field>
      <Field label="协作组织方式（顾客已同意两种模式及必要披露）" required>
        <select value={mode} onChange={(e) => setMode(e.target.value as 'RELAY' | 'DIRECT')}>
          <option value="RELAY">{COLLAB_MODE_LABEL.RELAY}</option>
          <option value="DIRECT">{COLLAB_MODE_LABEL.DIRECT}</option>
        </select>
      </Field>
      {rmaDetail && (
        <Field label="授权具体件（按件生效，不勾选的件供应商看不到）" required>
          <div>
            {rmaDetail.items.map((i: any) => (
              <label key={i.id} className="unit-pick" style={{ cursor: 'pointer' }}>
                <input type="checkbox" checked={itemIds.includes(i.id)} onChange={() => toggle(i.id, itemIds, setItemIds)} />
                <span className="mono">{i.unit_no}</span>
                <span className="tiny">{i.sku_key} · 原实付 {fen(i.unit_price_fen)}</span>
              </label>
            ))}
          </div>
        </Field>
      )}
      <Field label="可见字段（白名单）" required>
        <div className="row">
          {catalog && Object.entries(catalog.fields).map(([k, v]: [string, any]) => (
            <label key={k} className="unit-pick" style={{ cursor: 'pointer', padding: '6px 10px' }}>
              <input type="checkbox" checked={fields.includes(k)} onChange={() => toggle(k, fields, setFields)} />
              <span><b>{k}</b><div className="tiny">{v}</div></span>
            </label>
          ))}
        </div>
        <div className="tiny mt-8">硬禁止字段（后端 400）：{catalog?.hard_blocked.join('、')}</div>
      </Field>
      <Field label="对顾客的范围说明（将在同意页明示）">
        <textarea value={scope} onChange={(e) => setScope(e.target.value)} placeholder="如：仅本单两件耳机的故障现象、规格、仓检结论与本件照片" />
      </Field>
      <div className="row right">
        <Button onClick={onClose}>取消</Button>
        <Button variant="primary" disabled={busy} onClick={submit}>发起授权（待顾客同意）</Button>
      </div>
    </Modal>
  )
}
