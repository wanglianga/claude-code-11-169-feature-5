import { useEffect, useState } from 'react'
import { api } from '../api'
import { Button, Card, Loading, useToast } from '../components/ui'
import ScenarioView from '../components/ScenarioView'

export default function Drill() {
  const toast = useToast()
  const [scenarios, setScenarios] = useState<any[]>([])
  const [results, setResults] = useState<Record<string, any>>({})
  const [running, setRunning] = useState<string>('')
  const [allSummary, setAllSummary] = useState<any[] | null>(null)
  const [whatif, setWhatif] = useState<any>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    api.scenarios().then(setScenarios).finally(() => setLoading(false))
    api.whatifB().then(setWhatif).catch(() => {})
  }, [])

  const run = async (key: string) => {
    setRunning(key)
    setAllSummary(null)
    try {
      const r = await api.runScenario(key)
      setResults((p) => ({ ...p, [key]: r }))
      if (!r.ok) toast('error', `剧本 ${key} 有断言失败或异常`)
      else toast('success', `剧本「${r.title || key}」全部断言通过`)
      window.setTimeout(() => {
        document.getElementById(`result-${key}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }, 120)
    } catch (e: any) { toast('error', e.message) } finally { setRunning('') }
  }

  const runAll = async () => {
    setRunning('__all__')
    try {
      const r = await api.runAll()
      setAllSummary(r.summaries)
      const failed = r.summaries.filter((s: any) => !s.ok)
      const totalChecks = r.summaries.reduce((n: number, s: any) => n + (s.checks_total || 0), 0)
      toast(failed.length ? 'error' : 'success',
        failed.length ? `全部运行完成，${failed.length} 个剧本失败` : `全部 ${r.summaries.length} 个剧本、${totalChecks} 项断言通过`)
    } catch (e: any) { toast('error', e.message) } finally { setRunning('') }
  }

  if (loading) return <Loading />

  return (
    <>
      <div className="page-head spread">
        <div>
          <h1>本地演练中心</h1>
          <p>每个剧本都调用与线上端点相同的领域服务，按真实「申请 → 预留 → 撤销 → 购买 → 仓验 → 补货 → 付款」动作演算；时间为剧本脚本时间，<b>不预置完成日期或结果数据集</b>。并发场景使用真实线程竞争。</p>
        </div>
        <Button variant="primary" onClick={runAll} disabled={running === '__all__'}>{running === '__all__' ? '全部演算中…' : '一键运行全部剧本'}</Button>
      </div>

      {allSummary && (
        <Card title="一键运行汇总" className="mb-0">
          <div className="table-wrap"><table className="tbl">
            <thead><tr><th>剧本</th><th>结果</th><th>断言通过</th><th>错误</th></tr></thead>
            <tbody>{allSummary.map((s: any) => (
              <tr key={s.key}>
                <td>{s.title} <span className="tiny mono">{s.key}</span></td>
                <td><span className={`badge badge-${s.ok ? 'green' : 'red'}`}>{s.ok ? '通过' : '失败'}</span></td>
                <td>{s.checks_passed}/{s.checks_total}</td>
                <td className="tiny" style={{ color: 'var(--red)', maxWidth: 420 }}>{s.error || '—'}</td>
              </tr>
            ))}</tbody>
          </table></div>
        </Card>
      )}

      <div className="grid" style={{ gap: 16 }}>
        {scenarios.map((s) => (
          <Card key={s.key} title={
            <span className="row">{s.title} <span className="tiny mono" style={{ fontWeight: 400 }}>{s.key}</span></span>
          } extra={
            <Button size="sm" variant="primary" disabled={running === s.key || running === '__all__'} onClick={() => run(s.key)}>
              {running === s.key ? '运行中…' : results[s.key] ? '重新运行' : '运行剧本'}
            </Button>
          }>
            <p className="muted" style={{ margin: 0 }}>{s.description}</p>
            {results[s.key] && <div id={`result-${s.key}`} className="mt-16"><ScenarioView result={results[s.key]} /></div>}
          </Card>
        ))}
      </div>

      {whatif && (
        <Card title="附：协议二（验后预留）五日样例纯算对照 · 不写库" className="mb-0">
          <p className="muted">{whatif.note}</p>
          {whatif.steps.map((st: any, i: number) => (
            <div key={i} className="trace-step">
              <div className="trace-ts">{st.day}</div>
              <div><div className="trace-action">{st.action}</div>
                <div className="trace-detail">可售={st.sellable} {st.reserve_result ? `预留结果：${st.reserve_result}` : ''} {st.promise ? `承诺：${st.promise}` : ''}</div>
              </div>
            </div>
          ))}
        </Card>
      )}
    </>
  )
}
