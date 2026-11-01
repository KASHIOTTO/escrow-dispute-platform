import { useParams } from "react-router-dom"

export function DisputePage() {
    const {disputeId} = useParams<{disputeId: string}>()
    return (
        <section className="panel">
            <h2>Dispute #{disputeId}</h2>
            <p className="muted">dispute info</p>
        </section>
    )
}