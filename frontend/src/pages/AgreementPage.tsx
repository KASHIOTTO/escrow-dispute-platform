import { useParams } from "react-router-dom"

export function AgreementPage() {
    const {agreementId} = useParams<{agreementId: string}>()
    return (
        <section className="panel">
            <h2>Agreement #{agreementId}</h2>
            <p className="muted">milestone timeline/state</p>
        </section>
    )
}