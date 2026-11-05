import { env } from '../config/env'
import { authHeaders, clearSession } from './auth'
import { agreementUuid, disputeUuid, milestoneUuid } from './ids'

/** Response body of POST /api/v1/agreements/{agreement_id}/milestones/{milestone_id}/submit (201). */
export interface SubmissionResponse {
  milestone_id: string
  status: 'SUBMITTED'
  ipfs_metadata_url: string
  submitted_at: string
}

export interface IPFSUploadResponse {
  cid: string
  ipfs_url: string
  gateway_url: string
  filename: string | null
  content_type: string | null
  size_bytes: number | null
}

export interface DeliverableUpload {
  agreementId: bigint
  milestoneIndex: bigint
  title: string
  description: string
  file: File
}

export interface DisputeEvidenceUpload {
  agreementId: bigint
  milestoneIndex: bigint
  file: File
}

export interface DisputeEvidence {
  id: string
  title: string
  description: string
  file_cid: string
  ipfs_evidence_url: string
  evidence_json_cid: string | null
  submitted_by: string
  submitter_role: 'client' | 'contractor' | 'other'
  submitted_at: string | null
}

export interface DisputeEvidenceSubmissionResponse {
  evidence_id: string
  dispute_id: string
  ipfs_evidence_url: string
  timestamp: string
  erc1497_evidence_url: string | null
}

export interface DisputeDetail {
  state: string
  current_round: number
  phase_deadline: string | null
  winning_ruling: number | null
}

type FastApiError = { detail?: string | Array<{ loc?: unknown[]; msg?: string }> }

function describeError(status: number, body: FastApiError | null): string {
  const detail = body?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map((item) => `${(item.loc ?? []).slice(-1)[0] ?? 'request'}: ${item.msg ?? 'invalid'}`).join('; ')
  }
  return `Upload failed with HTTP ${status}`
}

/** Pushes the binary deliverable to the FastAPI IPFS proxy and returns the response plus the bare CID. */
export async function submitDeliverable(
  upload: DeliverableUpload,
  token: string,
): Promise<SubmissionResponse & { cid: string }> {
  const [agreementKey, milestoneKey] = await Promise.all([
    agreementUuid(env.chain.id, env.escrowAddress, upload.agreementId),
    milestoneUuid(env.chain.id, env.escrowAddress, upload.agreementId, upload.milestoneIndex),
  ])

  const form = new FormData()
  form.append('file', upload.file, upload.file.name)
  form.append('submission_title', upload.title)
  form.append('deliverable_description', upload.description)

  const response = await fetch(`${env.apiUrl}/api/v1/agreements/${agreementKey}/milestones/${milestoneKey}/submit`, {
    method: 'POST',
    headers: authHeaders(token),
    body: form, // the browser sets the multipart boundary header
  })
  if (response.status === 401) clearSession()
  const body = (await response.json().catch(() => null)) as (SubmissionResponse & FastApiError) | null
  if (!response.ok || !body) throw new Error(describeError(response.status, body))

  const prefix = 'ipfs://'
  if (!body.ipfs_metadata_url?.startsWith(prefix)) throw new Error('API response did not include an ipfs:// URL')
  return { ...body, cid: body.ipfs_metadata_url.slice(prefix.length) }
}

export async function uploadDisputeEvidence(
  upload: DisputeEvidenceUpload,
  token: string
): Promise<IPFSUploadResponse> {
  const form = new FormData()
  form.append('file', upload.file, upload.file.name)
  // form.append('submission_title', upload.title)
  // form.append('evidence_summary', upload.summary)

  const response = await fetch(`${env.apiUrl}/api/v1/ipfs/upload`, {
    method: 'POST',
    headers: authHeaders(token),
    body: form,
  })
  if (response.status === 401) clearSession()
  const body = (await response.json().catch(() => null)) as (IPFSUploadResponse & FastApiError) | null
  if (!response.ok || !body) throw new Error(describeError(response.status, body))
  if (!body.cid || body.ipfs_url !== `ipfs://${body.cid}`) {
    throw new Error('IPFS upload response did not include a valid CID and ipfs:// URL')
  }
  return body
}

export async function getDisputeEvidence(
  chainId: number,
  arbitratorAddress: string,
  arbitratorDisputeId: bigint,
  token: string,
): Promise<DisputeEvidence[]> {
  const backendDisputeId = await disputeUuid(chainId, arbitratorAddress, arbitratorDisputeId)
  const response = await fetch(`${env.apiUrl}/api/v1/disputes/${backendDisputeId}/evidence`, {
    headers: authHeaders(token),
  })
  if (response.status === 401) clearSession()
  const body = (await response.json().catch(() => null)) as (DisputeEvidence[] & FastApiError) | null
  if (!response.ok || !body) throw new Error(describeError(response.status, body))
  return body
}

export async function getDisputeDetail(
  chainId: number,
  arbitratorAddress: string,
  arbitratorDisputeId: bigint,
  token: string,
): Promise<DisputeDetail> {
  const backendDisputeId = await disputeUuid(chainId, arbitratorAddress, arbitratorDisputeId)
  const response = await fetch(`${env.apiUrl}/api/v1/disputes/${backendDisputeId}`, {
    headers: authHeaders(token),
  })
  if (response.status === 401) clearSession()
  const body = (await response.json().catch(() => null)) as (DisputeDetail & FastApiError) | null
  if (!response.ok || !body) throw new Error(describeError(response.status, body))
  return body
}

export async function registerDisputeEvidence(
  chainId: number,
  arbitratorAddress: string,
  arbitratorDisputeId: bigint,
  evidence: { title: string; summary: string; fileCid: string },
  token: string,
): Promise<DisputeEvidenceSubmissionResponse> {
  const backendDisputeId = await disputeUuid(chainId, arbitratorAddress, arbitratorDisputeId)
  const endpoint = `${env.apiUrl}/api/v1/disputes/${backendDisputeId}/evidence`

  // The escrow transaction can confirm before its DisputeRaised event reaches the API indexer.
  let indexed = false
  for (let attempt = 0; attempt < 30; attempt += 1) {
    const response = await fetch(endpoint, { headers: authHeaders(token) })
    if (response.status === 401) {
      clearSession()
      throw new Error('Your session expired. Sign in again before submitting evidence.')
    }
    if (response.ok) {
      indexed = true
      break
    }
    if (response.status !== 404) {
      const body = (await response.json().catch(() => null)) as FastApiError | null
      throw new Error(describeError(response.status, body))
    }
    await new Promise((resolve) => setTimeout(resolve, 500))
  }
  if (!indexed) {
    throw new Error('The dispute is not indexed yet. Please try submitting the evidence again shortly.')
  }

  const response = await fetch(endpoint, {
    method: 'POST',
    headers: { ...authHeaders(token), 'Content-Type': 'application/json' },
    body: JSON.stringify({
      evidence_title: evidence.title,
      evidence_summary: evidence.summary,
      file_cid: evidence.fileCid,
    }),
  })
  if (response.status === 401) clearSession()
  const body = (await response.json().catch(() => null)) as (DisputeEvidenceSubmissionResponse & FastApiError) | null
  if (!response.ok || !body) throw new Error(describeError(response.status, body))
  return body
}
