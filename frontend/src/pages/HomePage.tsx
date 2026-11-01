import { ClientReviewPayoutUI } from "../components/ClientReviewPayoutUI"
import { ContractorSubmissionInterface } from "../components/ContractorSubmissionInterface"
import { EmployerAgreementInterface } from "../components/EmployerAgreementInterface"

export function HomePage() {
    return (
        <div className="panels">
            <EmployerAgreementInterface />
            <ContractorSubmissionInterface />
            <ClientReviewPayoutUI />
        </div>
    )
}