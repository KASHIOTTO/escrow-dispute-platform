import { env } from '../config/env'
import { authHeaders, clearSession } from './auth'
import { agreementUuid, milestoneUuid } from './ids'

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
  // title: string
  // summary: string
  file: File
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
