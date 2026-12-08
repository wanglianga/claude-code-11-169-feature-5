import { Badge, CheckList, Card } from './ui'

export default function ScenarioView({ result }: { result: any }) {
  if (!result) return null
  return (
    <div>
      <div className="spread mb-0">
        <div className="row">
          <h3 style={{ fontSize: 16 }}>{result.title || result.key}</h3>
          <Badge tone={result.ok ? 'green' : 'red'}>{result.ok ? '剧本断言全部通过' : '存在失败/异常'}</Badge>
        </div>
        <span className="tiny mono">{result.key}</span>
      </div>
      {result.description && <p className="muted mt-8">{result.description}</p>}
      {result.error && <div className="error-box">剧本异常：{result.error}</div>}

      <Card title={`演算轨迹（${result.trace?.length || 0} 个真实动作，时间为剧本脚本时间）`}>
        {result.trace?.map((t: any) => (
          <div key={t.seq} className="trace-step">
            <div className="trace-ts">{t.ts?.replace('T', ' ').slice(5, 16)}</div>
            <div>
              <div className="trace-action">
                <span style={{ color: t.ok ? 'var(--green)' : 'var(--red)', marginRight: 6 }}>{t.ok ? '●' : '✕'}</span>
                {t.action}
              </div>
              {t.detail && Object.keys(t.detail).length > 0 && (
                <div className="trace-detail">{typeof t.detail === 'string' ? t.detail : JSON.stringify(t.detail, null, 1)}</div>
              )}
            </div>
          </div>
        ))}
      </Card>

      {result.checks?.length > 0 && (
        <Card title={`逐项断言（${result.checks.filter((c: any) => c.ok).length}/${result.checks.length} 通过）`}>
          {result.checks.map((c: any, i: number) => (
            <CheckList key={i} ok={c.ok}>
              {c.name}
              {!c.ok && c.detail !== undefined && <div className="tiny" style={{ color: 'var(--red)' }}>{JSON.stringify(c.detail)}</div>}
            </CheckList>
          ))}
        </Card>
      )}

      {result.final && Object.keys(result.final).length > 0 && (
        <Card title="最终状态">
          <div className="code-block">{JSON.stringify(result.final, null, 2)}</div>
        </Card>
      )}
    </div>
  )
}
