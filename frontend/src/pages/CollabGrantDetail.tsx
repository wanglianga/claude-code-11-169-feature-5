import { useCallback, useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import {
  api, fen, fmtTime, GRANT_STATUS_LABEL, COLLAB_MODE_LABEL, QUESTION_STATUS_LABEL, SUPPLIER_ACTION_KIND_LABEL, ApiError,
} from '../api'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, Field, Loading, Modal, StatusBadge, useToast } from '../components/ui'

export default function CollabGrantDetail() {
  const { id } = useParams()
  const { user } = useAuth()
  const toast = useToast()
  const nav = useNavigate()
  const [grant, setGrant] = useState<any | null>(null)
  const [rma, setRma] = useState<any | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState('')
  const [questionOpen, setQuestionOpen] = useState(false)

  const load = useCallback(async () => {
    setErr('')
    try {
      const g = await api.collabGrant(id!)
      setGrant(g)
      const r = await api.rma(g.rma_id)
      setRma(r)
    } catch (e: any) {
      setErr((e as ApiError).message)
    }
  }, [id])
  useEffect(() => { load() }, [load])

  const run = async (key: string, fn: () => Promise<any>, ok?: string) => {
    setBusy(key)
    try { await fn(); if (ok) toast('success', ok); await load() }
    catch (e: any) { toast('error', (e as ApiError).message) }
    finally { setBusy('') }
  }

  if (err && !grant) return <div className="error-box">{err}</div>
  if (!grant || !rma) return <Loading />

  const role = user?.role
  const isCs = role === 'cs' || role === 'admin'
  const isCustomer = role === 'customer'
  const isSupplier = role === 'supplier'
  const itemName = (itemId: string) => rma.items.find((i: any) => i.id === itemId)?.unit_no || itemId
  const revoked = grant.status === 'REVOKED' || grant.status === 'EXPIRED'

  return (
    <>
      <div className="page-head">
        <h1>协同授权 {grant.id}</h1>
        <p>
          <a onClick={() => nav(`/rma/${grant.rma_id}`)}>售后单 {grant.rma_id}</a> · 供应商 {grant.supplier?.name} ·
          模式：{COLLAB_MODE_LABEL[grant.mode]}
        </p>
        <div className="row mt-8">
          <StatusBadge map={GRANT_STATUS_LABEL} code={grant.status} />
          {grant.frozen !== undefined && grant.frozen && <Badge tone="red">供应商视图已冻结</Badge>}
        </div>
      </div>

      <Card title="授权范围（按单/按件/字段生效）">
        <dl className="kv">
          <dt>授权具体件</dt><dd>{grant.rma_item_ids.map((x: string) => <Badge key={x} tone="blue">{itemName(x)}</Badge>)}</dd>
          <dt>可见字段</dt><dd>{grant.allowed_fields.map((x: string) => <Badge key={x} tone="violet">{x}</Badge>)}</dd>
          <dt>范围说明</dt><dd>{grant.scope_summary}</dd>
          <dt>顾客同意</dt><dd>{grant.customer_consent === 'AGREED' ? `已同意（${fmtTime(grant.consented_at)}）` : grant.customer_consent === 'DECLINED' ? '已拒绝' : '待同意'}</dd>
          <dt>撤权/接回</dt><dd>{grant.revoked_at ? `${fmtTime(grant.revoked_at)} · ${grant.revoke_reason} · 接收人 ${grant.handback_user_id}（${grant.handback_note}）` : '—'}</dd>
        </dl>
        <div className="notice notice-info mt-12">
          顾客地址、其他购买记录、付款号/原付款人/退款/钱账不在任何授权字段内；导出、附件缩略图与接口返回都遵守本范围。
        </div>
        {isCustomer && grant.status === 'PENDING_CONSENT' && (
          <div className="row mt-12">
            <Button variant="primary" disabled={busy === 'agree'}
              onClick={() => run('agree', () => api.consentGrant(grant.id, true), '已同意，供应商可在范围内查看资料并处理')}>同意授权与必要披露</Button>
            <Button variant="danger" disabled={busy === 'decline'}
              onClick={() => run('decline', () => api.consentGrant(grant.id, false), '已拒绝，供应商看不到任何资料，问题留商家处理')}>拒绝</Button>
          </div>
        )}
        {(isCs || isCustomer) && !revoked && grant.status === 'ACTIVE' && (
          <div className="row mt-12">
            <Button variant="danger" size="sm" disabled={busy === 'revoke'}
              onClick={() => {
                const reason = prompt('撤权/终止原因（未决问题将交回接收人 u_chen）')
                if (reason) run('revoke', () => api.revokeGrant(grant.id, reason, 'u_chen'), '已撤权：供应商即刻冻结，未决问题交回商家')
              }}>撤权 / 终止协同（接回人：u_chen）</Button>
          </div>
        )}
      </Card>

      {isCs && grant.status === 'ACTIVE' && (
        <Card title="商家操作" extra={<Button size="sm" variant="primary" onClick={() => setQuestionOpen(true)}>＋ 发起明确问题</Button>}>
          <div className="tiny">从基础售后单发起明确问题并指定具体件；中转模式须再「转交」供应商才计时可见。</div>
        </Card>
      )}

      <Card title={`协同问题（${grant.questions?.length || 0}）`} className="mb-0">
        {(!grant.questions || grant.questions.length === 0) ? <Empty text="暂无问题" /> : grant.questions.map((q: any) => (
          <QuestionCard key={q.id} q={q} grant={grant} itemName={itemName} role={role!} isCs={isCs}
            isCustomer={isCustomer} isSupplier={isSupplier && user?.id === grant.supplier_user_id}
            revoked={revoked} onChanged={load} busy={busy} run={run} />
        ))}
      </Card>

      <NewQuestionModal open={questionOpen} onClose={() => setQuestionOpen(false)} grant={grant} rma={rma}
        onCreated={load} />
    </>
  )
}

function QuestionCard({ q, grant, itemName, role, isCs, isCustomer, isSupplier, revoked, onChanged, busy, run }: any) {
  const [detail, setDetail] = useState<any | null>(null)
  const [open, setOpen] = useState(false)
  useEffect(() => { if (open && !detail) api.collabQuestion(q.id).then(setDetail) }, [open, q.id, detail])
  const toast = useToast()
  const [text, setText] = useState('')
  const [decisionOpen, setDecisionOpen] = useState(false)

  return (
    <div className="unit-pick" style={{ flexDirection: 'column', alignItems: 'stretch', cursor: 'default' }}>
      <div className="spread">
        <div>
          <b>{q.title}</b> <StatusBadge map={QUESTION_STATUS_LABEL} code={q.status} />
          {q.recheck_required ? <Badge tone="amber">照片换件·须按新物复核</Badge> : null}
          <div className="tiny mono mt-8">{q.id} · 具体件 {itemName(q.rma_item_id)} · 建题 {fmtTime(q.created_at)}{q.forwarded_at ? ` · 转交 ${fmtTime(q.forwarded_at)}` : ''}</div>
        </div>
        <Button size="sm" onClick={() => setOpen(!open)}>{open ? '收起' : '展开会话/操作'}</Button>
      </div>

      {open && detail && (
        <div className="mt-12">
          <div className="tiny mb-0">问题内容：{q.detail}</div>
          <div className="timeline mt-12">
            {detail.messages.map((m: any) => (
              <li key={m.id} className={m.direction === 'TO_CUSTOMER' ? 't-ok' : m.direction === 'FROM_CUSTOMER' ? '' : 't-warn'}>
                <span className="dot" />
                <div className="t-head">
                  <span className="t-action">
                    {({ cs: '商家客服', customer: '顾客', supplier: '供应商' } as any)[m.sender_role]}
                    {m.direction === 'TO_CUSTOMER' ? ' → 对顾客' : m.direction === 'FROM_CUSTOMER' ? ' → 来件' : ' · 内部'}
                  </span>
                  <span className="t-time">{fmtTime(m.created_at)}</span>
                </div>
                <div className="t-detail">{m.content}</div>
                {m.identity_disclosed && <div className="tiny" style={{ color: 'var(--violet)' }}>身份与权限标注：{m.identity_disclosed}</div>}
              </li>
            ))}
          </div>

          {detail.supplier_actions?.length > 0 && (
            <div className="mt-8">
              <div className="section-title">供应商处理意见（仅产品事实/建议/补证请求，非退款承诺）</div>
              {detail.supplier_actions.map((a: any) => (
                <div key={a.id} className="notice notice-info">
                  <Badge tone="violet">{SUPPLIER_ACTION_KIND_LABEL[a.kind]}</Badge>
                  <div className="mt-8">{a.content}</div>
                  {a.suggested_refund_fen != null && <div className="tiny mt-8">建议金额：{fen(a.suggested_refund_fen)}（不构成退款承诺，供应商无权触发支付）</div>}
                </div>
              ))}
            </div>
          )}

          {detail.decisions?.length > 0 && (
            <div className="mt-8">
              <div className="section-title">商家正式决定（口径并列、商家负责）</div>
              {detail.decisions.map((d: any) => (
                <div key={d.id} className="notice notice-ok">
                  供应商建议 <b>{fen(d.supplier_suggested_fen)}</b> ｜ 商家规则 <b>{fen(d.merchant_rule_fen)}</b> ｜
                  正式 <b>{fen(d.final_refund_fen)}</b>（{d.final_decision}）
                  <div className="tiny mt-8">理由：{d.reason}</div>
                </div>
              ))}
            </div>
          )}

          {detail.attachments?.length > 0 && (
            <div className="mt-8">
              <div className="section-title">附件（缩略图按授权范围）</div>
              {detail.attachments.map((a: any) => (
                <div key={a.id} className="check-row">
                  <span className="check-icon" style={{ background: a.thumb_status === 'GRANT_SCOPED' ? 'var(--cyan)' : 'var(--gray)' }}>📎</span>
                  <span className="mono tiny">{a.filename}（{a.size_bytes}B）· 所指件 {itemName(a.rma_item_id)}{a.note ? ` · ${a.note}` : ''}</span>
                  {isSupplier && <Badge tone={a.thumbnail_available ? 'green' : 'gray'}>{a.thumbnail_available ? '缩略图可见（范围内）' : '超范围隐藏'}</Badge>}
                </div>
              ))}
            </div>
          )}

          {/* 商家：中转转交 */}
          {isCs && grant.mode === 'RELAY' && !q.forwarded_at && !revoked && (
            <div className="mt-12"><Button variant="warn" size="sm" disabled={busy === 'fwd'}
              onClick={() => run('fwd', () => api.forwardQuestion(q.id), '已正式转交供应商（第1小时完成，开始供应商计时）')}>正式转交供应商（开始计时）</Button></div>
          )}

          {/* 供应商：答复 / 请求补证 */}
          {isSupplier && !revoked && q.status !== 'CLOSED' && (
            <SupplierActions q={q} detail={detail} onDone={onChanged} />
          )}
          {isSupplier && revoked && <div className="notice notice-red mt-12">授权已撤权/终止：你不能再提交答复或查看新材料；以上历史保留你的当时身份，未决问题已交回商家。</div>}

          {/* 顾客：提交现象/附件、继续补证 */}
          {isCustomer && !revoked && grant.status === 'ACTIVE' && (
            <CustomerActions q={q} detail={detail} grant={grant} rmaItems={grant.rma_item_ids} onDone={onChanged} />
          )}

          {/* 商家：复核正式回复、冲突决定、关闭 */}
          {isCs && !revoked && q.status !== 'CLOSED' && (
            <div className="mt-12">
              <Field label="商家复核后正式回复顾客（供应商答复未经你复核不构成承诺）">
                <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="并列供应商意见与商家口径后，给出商家正式回复" />
              </Field>
              <div className="row">
                <Button variant="primary" size="sm" disabled={busy === 'reply' || !text.trim()}
                  onClick={() => run('reply', () => api.merchantReply(q.id, text, false), '已正式回复顾客（问题保留，可继续处理）').then(() => setText(''))}>正式回复（不关闭）</Button>
                <Button variant="success" size="sm" disabled={busy === 'close' || !text.trim()}
                  onClick={() => run('close', () => api.merchantReply(q.id, text, true), '已回复并关闭该问题').then(() => setText(''))}>回复并关闭</Button>
                <Button variant="warn" size="sm" onClick={() => setDecisionOpen(true)}>承诺冲突决定（如100 vs 50）</Button>
              </div>
              <DecisionModal open={decisionOpen} onClose={() => setDecisionOpen(false)} qid={q.id} onDone={onChanged} />
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function SupplierActions({ q, detail, onDone }: any) {
  const toast = useToast()
  const [kind, setKind] = useState<'FACT' | 'SUGGEST'>('FACT')
  const [content, setContent] = useState('')
  const [amount, setAmount] = useState('')
  const [recheck, setRecheck] = useState(false)
  const [proofText, setProofText] = useState('')
  const [busy, setBusy] = useState('')

  const submit = async () => {
    if (!content.trim()) { toast('error', '请填写答复内容'); return }
    setBusy('ans')
    try {
      await api.supplierAnswer(q.id, {
        kind, content,
        suggested_refund_fen: amount ? Math.round(parseFloat(amount) * 100) : undefined,
        recheck_ack: recheck,
      })
      toast('success', grantModeNote(detail))
      setContent(''); setAmount(''); setRecheck(false); onDone()
    } catch (e: any) { toast('error', e.message) } finally { setBusy('') }
  }

  return (
    <div className="mt-12">
      {q.recheck_required ? <div className="notice notice-warn">该问题附件已换成另一件：原判断挂起，必须勾选「按新物复核作答」，旧回复不会自动套用。</div> : null}
      <Field label="产品事实 / 处理建议（你无退换批准、退款承诺与支付权限）">
        <div className="row">
          <select style={{ width: 160 }} value={kind} onChange={(e) => setKind(e.target.value as 'FACT' | 'SUGGEST')}>
            <option value="FACT">产品事实 FACT</option>
            <option value="SUGGEST">处理建议 SUGGEST</option>
          </select>
          {kind === 'SUGGEST' && <input style={{ width: 200 }} placeholder="建议退款金额（元，可选）" value={amount} onChange={(e) => setAmount(e.target.value)} />}
        </div>
        <textarea className="mt-8" value={content} onChange={(e) => setContent(e.target.value)} placeholder="仅就授权件的产品事实作答" />
      </Field>
      {q.recheck_required && (
        <label className="unit-pick" style={{ cursor: 'pointer' }}>
          <input type="checkbox" checked={recheck} onChange={(e) => setRecheck(e.target.checked)} />
          我已基于新物（新照片所指具体件）重新核验，按新物复核作答
        </label>
      )}
      <div className="row">
        <Button variant="primary" size="sm" disabled={busy === 'ans'} onClick={submit}>提交限域答复</Button>
      </div>
      <Field label="请求顾客补证（已退款/办结单要求寄物会被后端拦截）" >
        <textarea value={proofText} onChange={(e) => setProofText(e.target.value)} placeholder="说明还需哪些本件现象/附件" />
      </Field>
      <Button variant="warn" size="sm" disabled={!proofText.trim()}
        onClick={async () => {
          try { await api.supplierRequestProof(q.id, proofText); toast('success', '补证请求已提交（直答模式直接对客并标身份）'); setProofText(''); onDone() }
          catch (e: any) { toast('error', e.message) }
        }}>请求补证</Button>
    </div>
  )
}

function grantModeNote(detail: any) {
  return detail.grant.mode === 'DIRECT' ? '直答已对顾客可见并标明供应商身份（非退款承诺）' : '答复已进入商家复核队列，未对顾客生效'
}

function CustomerActions({ q, grant, rmaItems, onDone }: any) {
  const toast = useToast()
  const [content, setContent] = useState('')
  const [file, setFile] = useState('')
  const [targetItem, setTargetItem] = useState(rmaItems[0] || '')
  const [followup, setFollowup] = useState('')
  const [busy, setBusy] = useState('')

  return (
    <div className="mt-12">
      <Field label="给出本件所需现象说明与附件（仅在授权范围内共享给该供应商）">
        <textarea value={content} onChange={(e) => setContent(e.target.value)} placeholder="描述故障现象、复测过程" />
      </Field>
      {grant.allowed_fields.includes('attachments') && (
        <div className="row">
          <input style={{ flex: 1 }} placeholder="附件文件名（本地模拟，如 video.mp4）" value={file} onChange={(e) => setFile(e.target.value)} />
          <select style={{ width: 240 }} value={targetItem} onChange={(e) => setTargetItem(e.target.value)}>
            {rmaItems.map((i: string) => <option key={i} value={i}>所指具体件：{i}</option>)}
          </select>
        </div>
      )}
      <div className="row mt-8">
        <Button variant="primary" size="sm" disabled={busy === 'mat'} onClick={async () => {
          setBusy('mat')
          try {
            await api.customerMaterial(q.id, {
              content,
              attachments: file ? [{ filename: file, rma_item_id: targetItem, size_bytes: 1024 }] : undefined,
            })
            toast('success', '材料已按授权范围共享；若所指为另一件将触发供应商复核')
            setContent(''); setFile(''); onDone()
          } catch (e: any) { toast('error', e.message) } finally { setBusy('') }
        }}>提交现象/附件</Button>
      </div>
      <Field label="不认可技术解释？可继续补证/追问（供应商点完成不会关闭你的原单）">
        <textarea value={followup} onChange={(e) => setFollowup(e.target.value)} placeholder="说明不认可之处与新证据" />
      </Field>
      <Button variant="ghost" size="sm" disabled={!followup.trim()} onClick={async () => {
        try { await api.customerFollowup(q.id, followup); toast('success', '已记录你的继续补证，问题回到处理中'); setFollowup(''); onDone() }
        catch (e: any) { toast('error', e.message) }
      }}>继续补证 / 追问</Button>
    </div>
  )
}

function DecisionModal({ open, onClose, qid, onDone }: any) {
  const toast = useToast()
  const [decision, setDecision] = useState<'ACCEPT' | 'PARTIAL' | 'REJECT'>('PARTIAL')
  const [reason, setReason] = useState('')
  const [ruleFen, setRuleFen] = useState('50')
  const [finalFen, setFinalFen] = useState('50')
  return (
    <Modal open={open} title="承诺冲突：商家正式决定" onClose={onClose}>
      <div className="notice notice-warn">
        供应商的金额建议与商家规则并列留痕；你代表商家明确作决定并向顾客解释。任何退款仍走商家既有审批与财务付款，供应商无权触发支付。
      </div>
      <Field label="决定类型">
        <select value={decision} onChange={(e) => setDecision(e.target.value as any)}>
          <option value="PARTIAL">PARTIAL 部分采纳（如建议100、规则50、正式50）</option>
          <option value="ACCEPT">ACCEPT 完全采纳供应商建议</option>
          <option value="REJECT">REJECT 不采纳</option>
        </select>
      </Field>
      <div className="form-row">
        <Field label="商家规则金额（元）"><input value={ruleFen} onChange={(e) => setRuleFen(e.target.value)} /></Field>
        <Field label="正式退款金额（元）"><input value={finalFen} onChange={(e) => setFinalFen(e.target.value)} /></Field>
      </div>
      <Field label="向顾客解释的理由（两口径并列说明）"><textarea value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      <div className="row right">
        <Button onClick={onClose}>取消</Button>
        <Button variant="primary" onClick={async () => {
          try {
            await api.merchantDecision(qid, {
              final_decision: decision, reason,
              merchant_rule_fen: Math.round(parseFloat(ruleFen || '0') * 100),
              final_refund_fen: Math.round(parseFloat(finalFen || '0') * 100),
            })
            toast('success', '决定已留痕；请在正式回复中向顾客解释两个口径')
            onClose(); onDone()
          } catch (e: any) { toast('error', e.message) }
        }}>确认商家决定</Button>
      </div>
    </Modal>
  )
}

function NewQuestionModal({ open, onClose, grant, rma, onCreated }: any) {
  const toast = useToast()
  const [itemId, setItemId] = useState(grant.rma_item_ids?.[0] || '')
  const [title, setTitle] = useState('')
  const [detail, setDetail] = useState('')
  return (
    <Modal open={open} title="发起明确问题（指定具体件）" onClose={onClose}>
      <Field label="问题所指具体件">
        <select value={itemId} onChange={(e) => setItemId(e.target.value)}>
          {grant.rma_item_ids.map((i: string) => {
            const unit = rma.items.find((x: any) => x.id === i)
            return <option key={i} value={i}>{unit?.unit_no || i} · {unit?.sku_key}</option>
          })}
        </select>
      </Field>
      <Field label="问题标题"><input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="如：该件为何装不上/连不上" /></Field>
      <Field label="问题内容（明确的产品事实问题）"><textarea value={detail} onChange={(e) => setDetail(e.target.value)} /></Field>
      <div className="row right">
        <Button onClick={onClose}>取消</Button>
        <Button variant="primary" onClick={async () => {
          if (!title.trim() || !detail.trim()) { toast('error', '标题与内容不能为空'); return }
          try {
            await api.createQuestion({ grant_id: grant.id, rma_item_id: itemId, title, detail })
            toast('success', grant.mode === 'RELAY' ? '问题已立项，中转模式请再点「正式转交」开始计时' : '问题已进入限域直答会话')
            setTitle(''); setDetail(''); onClose(); onCreated()
          } catch (e: any) { toast('error', e.message) }
        }}>发起问题</Button>
      </div>
    </Modal>
  )
}
