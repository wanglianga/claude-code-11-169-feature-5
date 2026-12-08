import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { Button, Card, CheckList, Loading } from '../components/ui'

export default function Commitment() {
  const nav = useNavigate()
  const [meta, setMeta] = useState<any>(null)
  const [whatif, setWhatif] = useState<any>(null)
  useEffect(() => {
    api.protocol().then(setMeta).catch(() => {})
    api.whatifB().then(setWhatif).catch(() => {})
  }, [])

  if (!meta) return <Loading />

  return (
    <>
      <div className="page-head">
        <h1>库存承诺说明：换货替换件何时从可售转为预留？</h1>
        <p>
          顾客获准换货、把原商品寄回，三天后仓库验过却说替换件已卖光——问题的根源是把「客服批准」误当成了「已经补发/保证现货」。
          本平台明确落实<b>一套库存协议</b>，并在此向顾客说明承诺形成的确切时点。
        </p>
      </div>

      <div className="notice notice-ok">
        <b>本平台落实的协议：{meta.name_cn}</b><br />
        {meta.promise_moment}
      </div>

      <div className="grid grid-2">
        <Card title="✅ 协议一（本应用实现）：客服批准即预留">
          <p className="muted">客服核资格与约定、点击「批准换货」的<b>同一数据库事务</b>内，系统对精确规格 SKU 执行原子条件占用：</p>
          <div className="code-block">可售 available = on_hand 在库 − reserved 预留
批准成功且 available ≥ 1：reserved + 1，生成 ACTIVE 预留
  → 库存承诺此刻形成（不是出库，不是发货）
批准时 available = 0：生成 WAITING 预留 + FIFO 等待队列
  → 页面明示「承诺尚未形成」，顾客须选继续等 / 改退款</div>
          <ul style={{ paddingLeft: 18 }}>
            {meta.rules.map((r: string, i: number) => <li key={i} style={{ marginBottom: 7 }}>{r}</li>)}
          </ul>
          <div className="flow-note">优点：较少让寄回后的顾客再等缺货；代价：未寄回甚至撤销者会先占正常销售库存——因此撤销只释放<b>本单本件</b>未消耗预留，且预留不等同出库。</div>
        </Card>

        <Card title="📖 协议二（商家同样认可，仅作对照演算）：验收合格后才预留">
          <p className="muted">客服批准只代表资格通过，不形成库存承诺；直到合格退件实际验收入仓后，才争取替换库存。</p>
          <div className="code-block">批准申请 → 不占用库存
退件逐件验收合格入隔离桶 → 尝试预留同款替换件
  有货：预留 → 补发
  无货：顾客必须明确「继续等补货」或「同意改退款」
       不能假称早先批准保证现货</div>
          <div className="flow-note">优点：少被没退回的申请占货、正常销售较早成交；代价：可能原件已收却没有替换件。本应用不建第二个库存引擎，下方提供按同一五日动作序列的<b>纯计算对照</b>。</div>
          <Button variant="primary" onClick={() => nav('/drill')}>前往演练中心运行真实剧本（协议一）</Button>
        </Card>
      </div>

      <Card title="题目样例对照：同款可售 2 件，A/B 第0日获准换货，B 第2日撤销，A 第3日退物合格；C/D 第1日各买1件；补货第5日到">
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>时间</th><th>动作</th><th>协议一：批准即预留（本平台）</th><th>协议二：验后才预留（对照）</th></tr></thead>
            <tbody>
              <tr><td className="nowrap">第0日</td><td>A/B 获准换货</td><td>各预留 1 件 → reserved=2，可售=0，承诺已形成</td><td>仅批准，不预留，可售仍=2</td></tr>
              <tr><td>第1日</td><td>C、D 依序各买1件</td><td>无货，进入销售等待队列（可等）</td><td>C、D 各买走1件，可售=0，即时成交</td></tr>
              <tr><td>第2日</td><td>B 未寄并撤销</td><td>仅释放 B 自己的预留 → 队列 FIFO 把1件分给 C，C 第2日可取</td><td>B 从未占库存，撤销无库存效果</td></tr>
              <tr><td>第3日</td><td>A 退物验收合格</td><td>A 的预留早在第0日有效 → 当天真实补发，A 实际拿到替换件</td><td>尝试预留但可售=0 → A 只能等第5日补货，<b>或明确同意改退款</b></td></tr>
              <tr><td>第5日</td><td>补货到达</td><td>D 按队列取得1件（A 已发货；最终在库1）</td><td>补货后为 A 预留并补发（或 A 已选择退款）</td></tr>
            </tbody>
          </table>
        </div>
        <div className="row mt-12">
          <Button variant="primary" onClick={() => nav('/drill')}>运行「经典五日样例」真实演算并查看逐项断言</Button>
          <Button onClick={() => nav('/apply')}>我要发起售后申请</Button>
        </div>
      </Card>

      {whatif && (
        <Card title="协议二 · 纯算对照轨迹（不写库、不动库存）">
          {whatif.steps.map((s: any, i: number) => (
            <div key={i} className="trace-step">
              <div className="trace-ts">{s.day}</div>
              <div>
                <div className="trace-action">{s.action}</div>
                <div className="trace-detail">{JSON.stringify({ ...s, day: undefined, action: undefined }, null, 0)}</div>
              </div>
            </div>
          ))}
          <div className="grid grid-2 mt-12">
            <CheckList ok>分支 A：{whatif.branch_wait[0].action} → {whatif.branch_wait[0].a_outcome}</CheckList>
            <CheckList ok>分支 B：{whatif.branch_refund[0].action} → {whatif.branch_refund[0].a_outcome}</CheckList>
          </div>
          <p className="tiny mt-8">{whatif.note}</p>
        </Card>
      )}

      <Card title="钱物对上的规则（本平台全部强制执行）">
        <div className="grid grid-2">
          <CheckList ok>退款始终只按<b>合格可退件</b>的原实付单价，退给<b>原付款人</b>；两件各50、退1件合格只退50，错物/多塞件独立核查。</CheckList>
          <CheckList ok>支付结果未知时按<b>原退款号查询</b>，幂等补记，绝不另退一次。</CheckList>
          <CheckList ok>仓检争议由<b>非原经办</b>复核；真实付款与出库只能经获准调整执行，历史事件只追加不覆写。</CheckList>
          <CheckList ok>换货已发后又请求退钱，走<b>单独调整审核</b>，不与已完成换货双履约。</CheckList>
          <CheckList ok>同一具体件任一时刻只占一张未结束申请；两人争最后件，写锁+条件更新只允许一人取得有效占用。</CheckList>
          <CheckList ok>换货退回原物进<b>隔离保管桶</b>，不会被误计为可售；转可售必须经 RESHELF 获准调整。</CheckList>
        </div>
      </Card>
    </>
  )
}
