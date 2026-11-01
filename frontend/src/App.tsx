import { Route, Routes } from "react-router-dom"
import { Layout } from "./components/Layout"
import { AgreementPage } from "./pages/AgreementPage"
import { AgreementsPage } from "./pages/AgreementsPage"
import { DashboardPage } from "./pages/DashboardPage"
import { DisputePage } from "./pages/DisputePage"
import { DisputesPage } from "./pages/DisputesPage"
import { HomePage } from "./pages/HomePage"
import { JurorPage } from "./pages/JurorPage"
import { NotFoundPage } from "./pages/NotFoundPage"

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<HomePage />} />
        <Route path="dashboard" element={<DashboardPage />} />
        <Route path="agreements" element={<AgreementsPage />} />
        <Route path="agreements/:agreementId" element={<AgreementPage />} />
        <Route path="disputes" element={<DisputesPage />} />
        <Route path="disputes/:disputeId" element={<DisputePage />} />
        <Route path="juror" element={<JurorPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}
