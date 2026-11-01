import type { MilestoneStateName } from "../hooks/useEscrowContracts"

export function StateBadge({state}:{state: MilestoneStateName}) {
    return(
        <span className={`badge badge--${state.toLowerCase()}`} data-testid="state-badge">
            {state}
        </span>
    )
}