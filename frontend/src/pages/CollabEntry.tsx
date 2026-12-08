import { useAuth } from '../auth'
import CollabCustomer from './CollabCustomer'
import CollabMerchant from './CollabMerchant'
import CollabSupplier from './CollabSupplier'

export default function CollabEntry() {
  const { user } = useAuth()
  if (user?.role === 'supplier') return <CollabSupplier />
  if (user?.role === 'customer') return <CollabCustomer />
  return <CollabMerchant /> // cs / admin
}
