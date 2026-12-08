import { useParams } from 'react-router-dom'
import RmaPanel from '../components/RmaPanel'

export default function RmaDetailPage() {
  const { id } = useParams<{ id: string }>()
  return (
    <>
      <div className="page-head">
        <h1>售后单详情与处理</h1>
        <p>申请、补证、交寄、验收、复核、预留、补发、退款的全部动作与事件都在此留痕；不同角色看到各自可执行的操作。</p>
      </div>
      {id && <RmaPanel rmaId={id} />}
    </>
  )
}
