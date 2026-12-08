// 统一 API 客户端：令牌存 localStorage，错误归一化为 ApiError。
const TOKEN_KEY = 'aftersales_token'
const USER_KEY = 'aftersales_user'

export interface UserInfo {
  id: string
  username: string
  name: string
  role: 'customer' | 'cs' | 'warehouse' | 'finance' | 'dispatch' | 'admin' | 'supplier'
  note?: string
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}
export function saveAuth(token: string, user: UserInfo) {
  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(USER_KEY, JSON.stringify(user))
}
export function getUser(): UserInfo | null {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  } catch {
    return null
  }
}
export function clearAuth() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}

export class ApiError extends Error {
  status: number
  code?: string
  extra?: any
  constructor(status: number, message: string, code?: string, extra?: any) {
    super(message)
    this.status = status
    this.code = code
    this.extra = extra
  }
}

async function request<T = any>(method: string, path: string, body?: any): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const resp = await fetch(`/api${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await resp.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = { detail: text }
  }
  if (!resp.ok) {
    const detail = data?.detail
    const message = typeof detail === 'string' ? detail : detail?.message || `请求失败 (${resp.status})`
    throw new ApiError(resp.status, message, data?.code, data?.extra)
  }
  return data as T
}

export const api = {
  get: <T = any>(path: string) => request<T>('GET', path),
  post: <T = any>(path: string, body?: any) => request<T>('POST', path, body ?? {}),
  login: (username: string, password: string) =>
    request<{ token: string; user: UserInfo }>('POST', '/auth/login', { username, password }),
  demoAccounts: () => api.get<{ password: string; accounts: any[] }>('/meta/demo-accounts'),
  protocol: () => api.get<any>('/meta/protocol'),
  skus: () => api.get<any[]>('/catalog/skus'),
  purchase: (sku_key: string, qty = 1) => api.post('/shop/orders', { sku_key, qty }),
  orders: () => api.get<any[]>('/orders'),
  rmas: (status?: string) => api.get<any[]>(`/rmas${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  rma: (id: string) => api.get<any>(`/rmas/${id}`),
  apply: (body: any) => api.post('/rmas', body),
  proof: (id: string, proof_text: string) => api.post(`/rmas/${id}/proof`, { proof_text }),
  cancel: (id: string, reason?: string) => api.post(`/rmas/${id}/cancel`, { reason }),
  decision: (id: string, decision: 'WAIT_RESTOCK' | 'SWITCH_REFUND') =>
    api.post(`/rmas/${id}/decision`, { decision }),
  requestRefund: (id: string) => api.post(`/rmas/${id}/request-refund`),
  handover: (id: string, tracking_no?: string) => api.post(`/rmas/${id}/return-handover`, { tracking_no }),
  csDecision: (id: string, decision: 'APPROVE' | 'REJECT', note?: string) =>
    api.post(`/rmas/${id}/cs-decision`, { decision, note }),
  csProofRequest: (id: string, note: string) => api.post(`/rmas/${id}/cs-proof-request`, { note }),
  inspect: (id: string, results: any[]) => api.post(`/rmas/${id}/inspect`, { results }),
  review: (caseId: string, decision: 'CONFIRM' | 'OVERTURN', note?: string) =>
    api.post(`/reviews/${caseId}/decide`, { decision, note }),
  returnArrive: (sid: string) => api.post(`/sim/return-shipments/${sid}/arrive`),
  shipmentDeliver: (sid: string) => api.post(`/sim/shipments/${sid}/deliver`),
  refunds: (status?: string) => api.get<any[]>(`/finance/refunds${status ? `?status=${status}` : ''}`),
  refundSubmit: (id: string, pay_mode: string) => api.post(`/finance/refunds/${id}/submit`, { pay_mode }),
  refundQuery: (id: string) => api.post(`/finance/refunds/${id}/query`),
  adjustments: (status?: string) => api.get<any[]>(`/adjustments${status ? `?status=${status}` : ''}`),
  moneyAdjustment: (rmaId: string, reason: string, amount_fen?: number) =>
    api.post(`/rmas/${rmaId}/money-adjustment`, { reason, amount_fen }),
  inventoryAdjustment: (kind: string, payload: any, note?: string) =>
    api.post('/ops/inventory-adjustments', { kind, payload, note }),
  reviewAdjustment: (id: string, decision: 'APPROVE' | 'REJECT', note?: string) =>
    api.post(`/adjustments/${id}/review`, { decision, note }),
  executeAdjustment: (id: string) => api.post(`/adjustments/${id}/execute`),
  shipReplacement: (id: string, body?: any) => api.post(`/rmas/${id}/ship-replacement`, body ?? {}),
  inventory: () => api.get<any[]>('/ops/inventory'),
  ledger: (sku?: string) => api.get<any[]>(`/ops/ledger${sku ? `?sku_key=${encodeURIComponent(sku)}` : ''}`),
  restock: (sku_key: string, qty: number, note?: string) => api.post('/ops/restock', { sku_key, qty, note }),
  waitlist: () => api.get<any[]>('/ops/waitlist'),
  reconcile: () => api.get<any>('/ops/reconcile'),
  workbench: () => api.get<any>('/workbench'),
  reset: () => api.post('/admin/reset'),
  scenarios: () => api.get<any[]>('/drill/scenarios'),
  runScenario: (key: string) => api.post<any>(`/drill/run/${key}`),
  runAll: () => api.post<any>('/drill/run-all'),
  drillRuns: () => api.get<any[]>('/drill/runs'),
  whatifB: () => api.get<any>('/drill/whatif/protocol-b'),

  // ---- 供应商协同（限域授权） ----
  collabFieldCatalog: () => api.get<any>('/collab/field-catalog'),
  collabSuppliers: () => api.get<any[]>('/collab/suppliers'),
  collabGrants: () => api.get<any[]>('/collab/grants'),
  collabGrant: (id: string) => api.get<any>(`/collab/grants/${id}`),
  createGrant: (body: any) => api.post('/collab/grants', body),
  consentGrant: (id: string, agree: boolean) => api.post(`/collab/grants/${id}/consent`, { agree }),
  revokeGrant: (id: string, reason: string, handback_user_id?: string) =>
    api.post(`/collab/grants/${id}/revoke`, { reason, handback_user_id }),
  exportGrant: (id: string) => api.get<any>(`/collab/grants/${id}/export`),
  createQuestion: (body: any) => api.post('/collab/questions', body),
  collabQuestion: (id: string) => api.get<any>(`/collab/questions/${id}`),
  forwardQuestion: (id: string) => api.post(`/collab/questions/${id}/forward`),
  supplierAnswer: (id: string, body: any) => api.post(`/collab/questions/${id}/supplier-answer`, body),
  supplierRequestProof: (id: string, content: string) =>
    api.post(`/collab/questions/${id}/supplier-request-proof`, { content }),
  customerMaterial: (id: string, body: any) => api.post(`/collab/questions/${id}/customer-material`, body),
  customerFollowup: (id: string, content: string) =>
    api.post(`/collab/questions/${id}/customer-followup`, { content }),
  relayNote: (id: string, content: string) => api.post(`/collab/questions/${id}/relay-note`, { content }),
  merchantReply: (id: string, content: string, close: boolean) =>
    api.post(`/collab/questions/${id}/merchant-reply`, { content, close }),
  merchantDecision: (id: string, body: any) => api.post(`/collab/questions/${id}/merchant-decision`, body),
  closeQuestion: (id: string, note: string) => api.post(`/collab/questions/${id}/close`, { note }),
  linkQuestions: (id: string, linked_question_id: string) =>
    api.post(`/collab/questions/${id}/link`, { linked_question_id }),
  collabAttachment: (id: string) => api.get<any>(`/collab/attachments/${id}`),
  supplierGrants: () => api.get<any[]>('/collab/supplier/grants'),
  supplierQuestions: () => api.get<any[]>('/collab/supplier/questions'),
  supplierRmaView: (rmaId: string) => api.get<any>(`/collab/supplier/rmas/${rmaId}`),
  collabWorkbench: () => api.get<any>('/collab/merchant/workbench'),
  collabMetrics: () => api.get<any>('/collab/metrics'),
  collabAccessLogs: () => api.get<any[]>('/collab/access-logs'),
}

// ------------------------------------------------------------ 格式化

export function fen(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—'
  return `¥${(n / 100).toFixed(2)}`
}

export function fmtTime(ts?: string | null): string {
  if (!ts) return '—'
  return ts.replace('T', ' ').slice(0, 16)
}

export const RMA_STATUS_LABEL: Record<string, { label: string; tone: string }> = {
  SUBMITTED: { label: '待客服核资格', tone: 'blue' },
  NEED_PROOF: { label: '待顾客补交付凭证', tone: 'amber' },
  CS_REJECTED: { label: '客服驳回', tone: 'red' },
  AWAIT_RETURN: { label: '已批准·待顾客交寄', tone: 'blue' },
  RETURN_IN_TRANSIT: { label: '退件在途', tone: 'cyan' },
  RETURN_ARRIVED: { label: '包裹到场·待验收', tone: 'amber' },
  DISPUTE_REVIEW: { label: '仓检差异·复核中', tone: 'orange' },
  INSPECTED_PASSED: { label: '验收合格', tone: 'green' },
  REPLACEMENT_READY: { label: '替换待补发', tone: 'violet' },
  REPLACEMENT_SHIPPED: { label: '替换已发货', tone: 'cyan' },
  WAIT_REPLACEMENT_STOCK: { label: '替换缺货·待选择', tone: 'amber' },
  REFUND_PENDING: { label: '待财务退款', tone: 'violet' },
  COMPLETED: { label: '已办结', tone: 'green' },
  CANCELLED: { label: '已撤销', tone: 'gray' },
  DISPUTE_RESOLVED: { label: '差异处理完结', tone: 'gray' },
}

export const INSPECT_LABEL: Record<string, string> = {
  PENDING: '待验收', PASSED: '合格', WRONG_ITEM: '错物/规格不符', MISSING: '少件/未见', DAMAGED: '损坏',
}

export const REFUND_STATUS_LABEL: Record<string, { label: string; tone: string }> = {
  DRAFT: { label: '待发起', tone: 'gray' },
  PAYING: { label: '支付中', tone: 'blue' },
  SUCCESS: { label: '退款成功', tone: 'green' },
  UNKNOWN: { label: '回执未知·待查询', tone: 'orange' },
  FAILED: { label: '支付失败', tone: 'red' },
  CANCELLED: { label: '已取消', tone: 'gray' },
}

export const RSV_STATUS_LABEL: Record<string, { label: string; tone: string }> = {
  ACTIVE: { label: '已预留（承诺形成）', tone: 'violet' },
  WAITING: { label: '等待库存（未承诺）', tone: 'amber' },
  RELEASED: { label: '已释放', tone: 'gray' },
  CONSUMED: { label: '已出库消耗', tone: 'green' },
}

export const SHIP_STATUS_LABEL: Record<string, string> = {
  CREATED: '已建单', HANDED_OVER: '已交承运/揽收', ARRIVED: '已到场', DELIVERED: '已妥投', CANCELLED: '已取消',
}

export const ACTION_LABEL: Record<string, string> = {
  APPLY: '提交申请', PROOF_SUBMIT: '提交补证', CS_REQUEST_PROOF: '客服要求补证', CS_APPROVE: '客服批准',
  CS_REJECT: '客服驳回', RESERVE_ACTIVE: '替换件预留', RESERVE_WAITING: '登记库存等待', RESERVE_ALLOCATED: '等待队列分配预留',
  RETURN_HANDOVER: '顾客交寄', PACKAGE_ARRIVED: '包裹到场', INSPECT_PASS: '验收合格', INSPECT_DISCREPANCY: '验收不符',
  REVIEW_CONFIRM: '复核维持不符', REVIEW_OVERTURN: '复核改判合格', CANCEL: '撤销申请',
  CUSTOMER_WAIT_RESTOCK: '顾客选择等补货', SWITCH_TO_REFUND: '顾客选择改退款',
  REFUND_DRAFT: '生成退款单', REFUND_PAID: '退款成功', PAY_RESULT_UNKNOWN: '支付回执丢失',
  REFUND_PAID_VIA_QUERY: '按退款号查询确认', REFUND_PAY_FAILED: '退款失败',
  REPLACEMENT_SHIP: '替换件真实发货', REPLACEMENT_DELIVERED: '替换件妥投', RMA_COMPLETED: '售后办结',
  CUSTOMER_REQUEST_REFUND: '顾客请求退款', ADJUSTMENT_REVIEW: '调整审批', ADJUSTMENT_REFUND_PAID: '调整退款付款',
  COLLAB_GRANT_REQUESTED: '发起供应商授权', COLLAB_CONSENT_AGREED: '顾客同意授权', COLLAB_CONSENT_DECLINED: '顾客拒绝授权',
  COLLAB_GRANT_REVOKED: '撤权/终止协同', COLLAB_QUESTION_HANDBACK: '未决问题接回商家',
  COLLAB_QUESTION_OPENED: '商家发起明确问题', COLLAB_QUESTION_FORWARDED: '商家转交供应商',
  COLLAB_SUPPLIER_ANSWER: '供应商产品答复', COLLAB_SUPPLIER_REQUEST_PROOF: '供应商请求补证',
  COLLAB_CUSTOMER_MATERIAL: '顾客提交现象/附件', COLLAB_CUSTOMER_FOLLOWUP: '顾客不认可继续补证',
  COLLAB_RECHECK_FLAGGED: '照片换件·须复核', COLLAB_MERCHANT_RELAY: '商家转述',
  COLLAB_MERCHANT_REPLY: '商家正式回复顾客', COLLAB_MERCHANT_DECISION: '商家冲突决定',
  COLLAB_QUESTION_CLOSED: '问题关闭', COLLAB_DUPLICATE_LINKED: '重复问题关联',
}

export const GRANT_STATUS_LABEL: Record<string, { label: string; tone: string }> = {
  PENDING_CONSENT: { label: '待顾客同意', tone: 'amber' },
  ACTIVE: { label: '授权生效中', tone: 'green' },
  REVOKED: { label: '已撤权/终止（冻结）', tone: 'red' },
  EXPIRED: { label: '顾客拒绝/已失效', tone: 'gray' },
}

export const COLLAB_MODE_LABEL: Record<string, string> = {
  RELAY: '商家窗口中转（转交→供应商答→商家复核，最早3小时）',
  DIRECT: '限域直答会话（供应商标身份直答，最早1小时看到产品回复）',
}

export const QUESTION_STATUS_LABEL: Record<string, { label: string; tone: string }> = {
  OPEN: { label: '待处理', tone: 'blue' },
  SUPPLIER_ANSWERED: { label: '供应商已答·待商家复核', tone: 'violet' },
  NEED_MORE_PROOF: { label: '等待顾客补证', tone: 'amber' },
  CUSTOMER_ANSWERED: { label: '顾客已补充/不认可', tone: 'cyan' },
  MERCHANT_REPLIED: { label: '商家已回复（未关闭）', tone: 'green' },
  CLOSED: { label: '已关闭', tone: 'gray' },
}

export const SUPPLIER_ACTION_KIND_LABEL: Record<string, string> = {
  FACT: '产品事实', SUGGEST: '处理建议（不构成退款承诺）', REQUEST_PROOF: '请求补证',
}
