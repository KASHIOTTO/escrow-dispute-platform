// import { useCallback, useEffect, useMemo, useState } from 'react'
import { useAllDisputes } from '../hooks/useEscrowContracts'
import { Link } from "react-router-dom"

export function ViewDisputeList({ refreshKey = 0 }: { refreshKey?: number }) {
    const { disputes, isLoading, error } = useAllDisputes(refreshKey)

        if (isLoading) return <p>Loading disputes…</p>
        if (error) return <p role="alert">{error.message}</p>

        return <div><h2>Dispute List</h2>
            <ul>
                {disputes.length === 0 ? <p className="muted">None yet.</p> :
                disputes.map((dispute) => 
                    (<li key={`${dispute.agreementId}-${dispute.milestoneId}`}>
                        <Link to={`/disputes/${dispute.disputeId}`}>
                            Dispute #{`${dispute.disputeId}`}
                        </Link>
                        <p className='muted'>
                            Agreement #{`${dispute.agreementId}`}, 
                            milestone #{`${dispute.milestoneId}`}
                        </p>
                    </li>))}
            </ul>
        </div>
}
