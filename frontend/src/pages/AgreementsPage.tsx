import { Link } from "react-router-dom"
import { useReadContract } from "wagmi"
import { milestoneEscrowAbi } from "../abis/MilestoneEscrow"
import { env } from "../config/env"

export function AgreementsPage() {
    const {data:count} = useReadContract({
        address: env.escrowAddress, abi: milestoneEscrowAbi, chainId: env.chain.id, functionName: 'agreementCount'
    })
    const ids = Array.from({length:Number(count ?? 0n)}, (_,i)=>i+1)

    return (
        <section className="panel">
            <h2>Agreements</h2>
            {ids.length === 0 ? <p className="muted">None yet.</p> : (
                <ul>{ids.map((id) => <li key={id}><Link to={`/agreements/${id}`}>Agreement #{id}</Link></li>)}</ul>
            )}
        </section>
    )
}