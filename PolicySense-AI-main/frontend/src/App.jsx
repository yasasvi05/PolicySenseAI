import { Navigate, Route, Routes } from 'react-router-dom'
import { useAuth } from './context/AuthContext'
import AppLayout from './components/layout/AppLayout'
import Landing from './pages/Landing'
import Login from './pages/Login'
import Register from './pages/Register'
import Dashboard from './pages/customer/Dashboard'
import Assistant from './pages/customer/Assistant'
import PolicyDetails from './pages/customer/PolicyDetails'
import Payments from './pages/customer/Payments'
import PaymentPlan from './pages/customer/PaymentPlan'
import WhatIf from './pages/customer/WhatIf'
import Alerts from './pages/customer/Alerts'
import Renewals from './pages/customer/Renewals'
import Claims from './pages/customer/Claims'
import Notifications from './pages/customer/Notifications'
import Profile from './pages/customer/Profile'
import AdminDashboard from './pages/admin/AdminDashboard'
import Documents from './pages/admin/Documents'
import Customers from './pages/admin/Customers'
import CustomerDetail from './pages/admin/CustomerDetail'
import Analytics from './pages/admin/Analytics'
import Quality from './pages/admin/Quality'

function Guard({ role, children }) {
  const { user } = useAuth()
  if (!user) return <Navigate to="/login" replace />
  if (user.role !== role) return <Navigate to={user.role === 'admin' ? '/admin' : '/app'} replace />
  return children
}

// Policy, payments, renewals and claims exist only for insurance customers.
// Banking customers who open these URLs are sent back to their dashboard.
function InsuranceOnly({ children }) {
  const { user } = useAuth()
  if (user?.domain === 'banking') return <Navigate to="/app" replace />
  return children
}

// Security alerts exist only for banking customers.
function BankingOnly({ children }) {
  const { user } = useAuth()
  if (user?.domain !== 'banking') return <Navigate to="/app" replace />
  return children
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
      <Route path="/app" element={<Guard role="customer"><AppLayout role="customer" /></Guard>}>
        <Route index element={<Dashboard />} />
        <Route path="assistant" element={<Assistant />} />
        <Route path="policy" element={<InsuranceOnly><PolicyDetails /></InsuranceOnly>} />
        <Route path="payments" element={<InsuranceOnly><Payments /></InsuranceOnly>} />
        <Route path="payment-plan" element={<InsuranceOnly><PaymentPlan /></InsuranceOnly>} />
        <Route path="what-if" element={<InsuranceOnly><WhatIf /></InsuranceOnly>} />
        <Route path="alerts" element={<BankingOnly><Alerts /></BankingOnly>} />
        <Route path="renewals" element={<InsuranceOnly><Renewals /></InsuranceOnly>} />
        <Route path="claims" element={<InsuranceOnly><Claims /></InsuranceOnly>} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="profile" element={<Profile />} />
      </Route>
      <Route path="/admin" element={<Guard role="admin"><AppLayout role="admin" /></Guard>}>
        <Route index element={<AdminDashboard />} />
        <Route path="documents" element={<Documents />} />
        <Route path="customers" element={<Customers />} />
        <Route path="customers/:id" element={<CustomerDetail />} />
        <Route path="analytics" element={<Analytics />} />
        <Route path="quality" element={<Quality />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
