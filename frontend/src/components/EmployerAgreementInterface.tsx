import { useEffect, useState, type FormEvent } from 'react'
import { isAddress, isHex, parseEther, type Address, type Hex } from 'viem'
import { useAccount } from 'wagmi'
import { env } from '../config/env'
import { useCreateAgreement, useFundMilestone } from '../hooks/useEscrowContracts'
import { TxStatus } from './TxStatus'

const SEVEN_DAYS_MS = 7 * 24 * 60 * 60 * 1000

/** Value for <input type="datetime-local"> in the browser's local time zone. */
function toLocalInputValue(date: Date): string {
  const offsetMs = date.getTimezoneOffset() * 60 * 1000
  return new Date(date.getTime() - offsetMs).toISOString().slice(0, 16)
}

function parsePositiveEth(value: string): bigint | null {
  try {
    const wei = parseEther(value.trim())
    return wei > 0n ? wei : null
  } catch {
    return null
  }
}

const isUint = (value: string) => /^\d+$/.test(value.trim())

/** Employer (client) flow: designate a contractor + terms, then escrow ETH for a milestone. */
export function EmployerAgreementInterface() {
  const { address, isConnected } = useAccount()

  const [contractor, setContractor] = useState('')
  const [arbitrator, setArbitrator] = useState<string>(env.defaultArbitrator)
  const [extraData, setExtraData] = useState('0x')

  const [agreementId, setAgreementId] = useState('')
  const [milestoneIndex, setMilestoneIndex] = useState('1')
  const [amountEth, setAmountEth] = useState('')
  const [deadline, setDeadline] = useState(() => toLocalInputValue(new Date(Date.now() + SEVEN_DAYS_MS)))
  const [fundedSummary, setFundedSummary] = useState('')

  const create = useCreateAgreement()
  const fund = useFundMilestone()

  useEffect(() => {
    if (create.agreementId !== undefined) setAgreementId(create.agreementId.toString())
  }, [create.agreementId])

  const contractorError =
    contractor && !isAddress(contractor)
      ? 'Enter a valid 0x address'
      : address && contractor.toLowerCase() === address.toLowerCase()
        ? 'The contractor must be a different wallet than the client'
        : null
  const arbitratorError = arbitrator && !isAddress(arbitrator) ? 'Enter a valid 0x address' : null
  const extraDataError = isHex(extraData) ? null : 'Must be hex (use 0x for none)'
  const canCreate =
    isConnected && !!contractor && !contractorError && !!arbitrator && !arbitratorError && !extraDataError

  const amountWei = parsePositiveEth(amountEth)
  const deadlineSeconds = deadline ? BigInt(Math.floor(new Date(deadline).getTime() / 1000)) : 0n
  const deadlineError = deadline && deadlineSeconds * 1000n <= BigInt(Date.now()) ? 'Deadline must be in the future' : null
  const canFund =
    isConnected && isUint(agreementId) && isUint(milestoneIndex) && amountWei !== null && !!deadline && !deadlineError

  function onCreate(event: FormEvent) {
    event.preventDefault()
    if (!canCreate) return
    fund.reset()
    create.createAgreement(contractor as Address, arbitrator as Address, extraData as Hex)
  }

  function onFund(event: FormEvent) {
    event.preventDefault()
    if (!canFund || amountWei === null) return
    setFundedSummary(`Milestone #${milestoneIndex} of agreement #${agreementId} funded with ${amountEth.trim()} ETH`)
    fund.fundMilestone(BigInt(agreementId), BigInt(milestoneIndex), deadlineSeconds, amountWei)
  }

  return (
    <section className="panel" aria-labelledby="employer-heading">
      <h2 id="employer-heading">Employer · Create &amp; fund an agreement</h2>

      <form onSubmit={onCreate} className="form">
        <h3>1. Agreement terms</h3>
        <label>
          Contractor wallet
          <input value={contractor} onChange={(e) => setContractor(e.target.value.trim())} placeholder="0x…" />
        </label>
        {contractorError && <span className="field-error">{contractorError}</span>}
        <label>
          Arbitrator contract
          <input value={arbitrator} onChange={(e) => setArbitrator(e.target.value.trim())} placeholder="0x…" />
        </label>
        {arbitratorError && <span className="field-error">{arbitratorError}</span>}
        <label>
          Arbitrator extra data (hex)
          <input value={extraData} onChange={(e) => setExtraData(e.target.value.trim())} />
        </label>
        {extraDataError && <span className="field-error">{extraDataError}</span>}
        <button type="submit" disabled={!canCreate || create.isPending || create.isConfirming}>
          Create agreement
        </button>
        <TxStatus
          testId="create-agreement-status"
          hash={create.hash}
          isPending={create.isPending}
          isConfirming={create.isConfirming}
          isSuccess={create.isSuccess}
          error={create.error}
          successMessage={`Agreement #${create.agreementId?.toString() ?? '?'} created`}
        />
      </form>

      <form onSubmit={onFund} className="form">
        <h3>2. Escrow a milestone deposit</h3>
        <label>
          Agreement ID
          <input value={agreementId} onChange={(e) => setAgreementId(e.target.value.trim())} inputMode="numeric" />
        </label>
        <label>
          Milestone #
          <input value={milestoneIndex} onChange={(e) => setMilestoneIndex(e.target.value.trim())} inputMode="numeric" />
        </label>
        <label>
          Amount (ETH)
          <input value={amountEth} onChange={(e) => setAmountEth(e.target.value)} inputMode="decimal" placeholder="1.0" />
        </label>
        {amountEth && amountWei === null && <span className="field-error">Enter an amount greater than 0</span>}
        <label>
          Deadline
          <input type="datetime-local" value={deadline} onChange={(e) => setDeadline(e.target.value)} />
        </label>
        {deadlineError && <span className="field-error">{deadlineError}</span>}
        <button type="submit" disabled={!canFund || fund.isPending || fund.isConfirming}>
          Deposit ETH into escrow
        </button>
        <TxStatus
          testId="fund-milestone-status"
          hash={fund.hash}
          isPending={fund.isPending}
          isConfirming={fund.isConfirming}
          isSuccess={fund.isSuccess}
          error={fund.error}
          successMessage={fundedSummary}
        />
      </form>
    </section>
  )
}
