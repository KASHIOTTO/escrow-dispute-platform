import { Link } from "react-router-dom"
import { useAccount, useReadContract } from "wagmi"
import { milestoneEscrowAbi } from "../abis/MilestoneEscrow"
import { env } from "../config/env"
import { useAgreement, useMilestones, type MilestoneRow } from "../hooks/useEscrowContracts"
import { StateBadge } from "../components/StateBadge"

type Role = "client" | "contractor"
const FINISHED = ["Approved", "Resolved", "Refunded"]

const same = (a?: string, b?: string) => !!a && !!b && a.toLowerCase() === b.toLowerCase()
const short = (addr: string) => `${addr.slice(0,6)}...${addr.slice(-4)}`

function currentMilestone(milestones: MilestoneRow[]) {
    const loaded = milestones.filter((m): m is Extract<MilestoneRow, {loaded:true}> => m.loaded)
    return loaded.find((m) => !FINISHED.includes(m.state)) ?? loaded[loaded.length - 1]
}

function CurrentState({ id, milestoneCount }: { id: bigint; milestoneCount: bigint }) {
    const { milestones } = useMilestones(id, milestoneCount)
    if (milestoneCount === 0n) return null
    const current = currentMilestone(milestones)
    return (
        <>
            {" · "}
            {current ? (
                <>
                    <StateBadge state={current.state} />{" "}
                    <span className="muted">(milestone {String(current.id)})</span>
                </>
            ) : (
                <span className="muted">loading</span>
            )}
        </>
    )
}

function AgreementRow({id, role, address}: {id:bigint; role:Role; address:string}) {
    const {agreement, isLoading, error} = useAgreement(id)

    if (isLoading || error || !agreement) return null
    if (!same(address, agreement[role])) return null

    const counterparty = role === "client" ? agreement.contractor : agreement.client
    
    return (
        <li>
            <Link to={`/agreements/${id}`}>Agreement #{String(id)}</Link>
            {" · "}
            <span className="muted">
                {role === "client" ? "Contractor" : "Client"}: <code>{short(counterparty)}</code>
            </span>
            {" · "}
            <span className="muted">{String(agreement.milestoneCount)} milestones</span>
            <CurrentState id={id} milestoneCount={agreement.milestoneCount} />
        </li>
    ) 
}

function Section({title, role, ids, address}: {title:string; role:Role; ids:bigint[]; address:string}) {
    return (
        <section>
            <h3>{title}</h3>
            <ul>
                {ids.map((id) => (
                    <AgreementRow key={String(id)} id={id} role={role} address={address} />
                ))}
            </ul>
            <p className="muted dashboard-empty">None yet.</p>
        </section>
    )
}  

export function DashboardPage() {
    const {address, isConnected} = useAccount()

    const {data: count, isLoading, error} = useReadContract({
        address: env.escrowAddress,
        abi: milestoneEscrowAbi,
        chainId: env.chain.id,
        functionName: "agreementCount"
    })

    if (!isConnected || !address) {
        return (
            <section className="panel">
                <h2>Dashboard</h2>
                <p className="muted">Connect your wallet to see agreements.</p>
            </section>
        )
    }

    if (isLoading) {
        return(
            <section className="panel">
                <h2>Dashboard</h2>
                <p className="muted">Loading agreements.</p>
            </section>
        )
    }

    if (error) {
        return (
            <section className="panel">
                <h2>Dashboard</h2>
                <p className="status status--error">Could not load agreements: {error.message}</p>
            </section>
        )
    }

    const ids = Array.from({length: Number(count ?? 0n)}, (_,i) => BigInt(i+1))
 
    return (
        <section className="panel">
            <h2>Dashboard</h2>
            <p className="muted">
                Connected as <code>{short(address)}</code>
            </p>
            <Section title="As client" role="client" ids={ids} address={address} />
            <Section title="As contractor" role="contractor" ids={ids} address={address} />
        </section>
    )
}