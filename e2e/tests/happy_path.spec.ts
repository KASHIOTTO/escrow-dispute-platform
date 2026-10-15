import { createHash } from 'node:crypto'
import { expect, test, type Browser, type Page } from '@playwright/test'

const ANVIL_RPC_URL = process.env.ANVIL_RPC_URL ?? 'http://127.0.0.1:8545'
const ESCROW_CONTRACT_ADDRESS = process.env.ESCROW_CONTRACT_ADDRESS ?? '0x5FbDB2315678afecb367f032d93F642f64180aa3'
// Anvil default accounts #0 and #1 (selected in the app with ?account=0 / ?account=1).
const CLIENT = '0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266'
const CONTRACTOR = '0x70997970C51812dc3A010C7d01b50e0d17dc79C8'
const ONE_ETH = 10n ** 18n

const DELIVERABLE = Buffer.from(`%PDF-1.7\nMilestone 1 deliverable ${Date.now()}\n\u0000\u0001binary-tail`, 'binary')

async function rpc<T>(method: string, params: unknown[] = []): Promise<T> {
  const response = await fetch(ANVIL_RPC_URL, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }),
  })
  const body = (await response.json()) as { result?: T; error?: { message: string } }
  if (body.error) throw new Error(body.error.message)
  return body.result as T
}

const balanceOf = async (address: string) => BigInt(await rpc<string>('eth_getBalance', [address, 'latest']))

/** The CID the backend returns in IPFS_MOCK mode: base58btc(0x1220 || sha256(file)). */
function expectedMockCid(content: Buffer): string {
  const alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
  const bytes = Buffer.concat([Buffer.from([0x12, 0x20]), createHash('sha256').update(content).digest()])
  let value = BigInt(`0x${bytes.toString('hex')}`)
  let encoded = ''
  while (value > 0n) {
    encoded = alphabet[Number(value % 58n)] + encoded
    value /= 58n
  }
  return encoded
}

async function openAs(browser: Browser, account: 0 | 1, expectedAddress: string): Promise<Page> {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto(`/?account=${account}`)
  await page.getByRole('button', { name: 'Connect Mock Connector' }).click()
  await expect(page.getByTestId('connected-address')).toHaveText(expectedAddress)
  return page
}

test.beforeAll(async () => {
  // The anvil web server reports ready when its port opens; the deploy finishes a few seconds later.
  await expect
    .poll(async () => rpc<string>('eth_getCode', [ESCROW_CONTRACT_ADDRESS, 'latest']).catch(() => '0x'), {
      message: `MilestoneEscrow is deployed at ${ESCROW_CONTRACT_ADDRESS}`,
      timeout: 180_000,
    })
    .not.toBe('0x')
})

test('agreement creation → escrow deposit → IPFS deliverable upload → approval → payout', async ({ browser }) => {
  const clientPage = await openAs(browser, 0, CLIENT)
  const contractorPage = await openAs(browser, 1, CONTRACTOR)
  const cid = expectedMockCid(DELIVERABLE)
  let agreementId = ''

  await test.step('Client designates the contractor and creates the agreement on-chain', async () => {
    const employer = clientPage.getByRole('region', { name: /Employer/ })
    await employer.getByLabel('Contractor wallet').fill(CONTRACTOR)
    await employer.getByRole('button', { name: 'Create agreement' }).click()
    const status = employer.getByTestId('create-agreement-status')
    await expect(status).toHaveText(/Agreement #\d+ created/)
    agreementId = /#(\d+)/.exec((await status.textContent()) ?? '')![1]
  })

  await test.step('Client escrows 1 ETH for milestone #1', async () => {
    const employer = clientPage.getByRole('region', { name: /Employer/ })
    await expect(employer.getByLabel('Agreement ID')).toHaveValue(agreementId)
    await employer.getByLabel('Milestone #').fill('1')
    await employer.getByLabel('Amount (ETH)').fill('1')
    await employer.getByRole('button', { name: 'Deposit ETH into escrow' }).click()
    await expect(employer.getByTestId('fund-milestone-status')).toHaveText(
      `Milestone #1 of agreement #${agreementId} funded with 1 ETH`,
    )
  })

  await test.step('Contractor uploads the deliverable through the FastAPI IPFS proxy', async () => {
    const contractor = contractorPage.getByRole('region', { name: /Contractor/ })
    await contractor.getByLabel('Agreement ID').fill(agreementId)
    await contractor.getByLabel('Milestone #').fill('1')
    await contractor.getByLabel('Submission title').fill('Frontend Interface Implementation')
    await contractor.getByLabel('Deliverable description').fill('Responsive dashboard with wallet integration.')
    await contractor.getByLabel('Deliverable file').setInputFiles({
      name: 'deliverable.pdf',
      mimeType: 'application/pdf',
      buffer: DELIVERABLE,
    })

    const apiResponse = contractorPage.waitForResponse(
      (response) => response.url().includes('/submit') && response.request().method() === 'POST',
    )
    await contractor.getByRole('button', { name: 'Upload to IPFS' }).click()
    const response = await apiResponse
    expect(response.status()).toBe(201)
    const body = await response.json()
    expect(body).toMatchObject({ status: 'SUBMITTED', ipfs_metadata_url: `ipfs://${cid}` })
    expect(body.milestone_id).toMatch(/^[0-9a-f-]{36}$/)

    await expect(contractor.getByTestId('deliverable-cid')).toHaveText(cid)
  })

  await test.step('Contractor anchors the CID on-chain (submitMilestone)', async () => {
    const contractor = contractorPage.getByRole('region', { name: /Contractor/ })
    await contractor.getByRole('button', { name: 'Record submission on-chain' }).click()
    await expect(contractor.getByTestId('submit-milestone-status')).toHaveText(/recorded on-chain/)
  })

  await test.step('Client reviews the IPFS evidence and releases the payout', async () => {
    const review = clientPage.getByRole('region', { name: /Client/ })
    await review.getByLabel('Agreement ID').fill(agreementId)
    await review.getByLabel('Milestone #').fill('1')
    await expect(review.getByTestId('milestone-state')).toHaveText('Submitted')
    await expect(review.getByTestId('milestone-amount')).toHaveText('1 ETH')
    await expect(review.getByTestId('evidence-link')).toHaveText(`ipfs://${cid}`)
    await expect(review.getByTestId('evidence-link')).toHaveAttribute('href', new RegExp(`/ipfs/${cid}$`))

    const contractorBalanceBefore = await balanceOf(CONTRACTOR)
    await review.getByRole('button', { name: 'Approve & release payout' }).click()
    await expect(review.getByTestId('approve-status')).toHaveText('Payout of 1 ETH released to the contractor')
    await expect(review.getByTestId('milestone-state')).toHaveText('Approved')

    // approveMilestone gas is paid by the client, so the contractor receives exactly the escrowed amount.
    expect((await balanceOf(CONTRACTOR)) - contractorBalanceBefore).toBe(ONE_ETH)
  })
})
