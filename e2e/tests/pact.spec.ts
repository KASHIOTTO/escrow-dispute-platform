import { expect, test, type Browser, type Page } from '@playwright/test'

const ANVIL_RPC_URL = process.env.ANVIL_RPC_URL ?? 'http://127.0.0.1:8545'
const API_URL = process.env.E2E_API_URL ?? 'http://127.0.0.1:8000'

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

interface DemoAccount {
  username: string
  name: string
  wallet_address: string
}
let accounts: DemoAccount[] = []
const account = (username: string) => accounts.find((a) => a.username === username)!

/** A separate browser context signed in as a seeded demo account (the local chain signs for it). */
async function signInAs(browser: Browser, username: string): Promise<Page> {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto('/login')
  await page.locator(`.demo-account[data-username="${username}"]`).click()
  await expect(page.getByRole('button', { name: 'Account menu' })).toBeVisible()
  return page
}

test.beforeAll(async () => {
  // The seed runs when the backend boots (after Anvil has deployed the contracts); wait for its accounts.
  await expect
    .poll(
      async () => {
        const response = await fetch(`${API_URL}/api/v1/auth/demo-accounts`).catch(() => null)
        accounts = response?.ok ? ((await response.json()).accounts as DemoAccount[]) : []
        return accounts.length
      },
      { message: 'demo accounts are seeded', timeout: 240_000 },
    )
    .toBeGreaterThan(20)
})

test('browse → order → accept → fund → deliver → approve → review', async ({ browser }) => {
  const client = await signInAs(browser, 'daniel_okafor')
  const seller = await signInAs(browser, 'lena_brandt')

  // The client finds the listing through search and requests the basic package.
  await client.getByRole('textbox', { name: 'Search services' }).first().fill('minimalist logo')
  await client.getByRole('button', { name: 'Search' }).first().click()
  await client.getByRole('link', { name: 'I will design a minimalist logo and brand mark' }).first().click()
  await expect(client.locator('.package-foot')).toContainText('Design & Visual Arts Court')
  await client.getByRole('button', { name: /^Continue/ }).click()
  await client.getByLabel('What do you need?').fill('A logo for my farming game: a sprouting seed, two colours.')
  await client.getByRole('button', { name: 'Send request' }).click()
  await expect(client).toHaveURL(/\/orders\/[0-9a-f-]{36}$/)
  const orderUrl = client.url()
  await expect(client.locator('.order-head .badge')).toHaveText('Requested')

  // The contractor opens the order and accepts.
  await seller.goto(orderUrl)
  await seller.getByRole('button', { name: 'Accept order' }).click()
  await expect(seller.locator('.order-head .badge')).toHaveText('Awaiting funding')

  // The client funds the first milestone: the escrow contract now holds 0.04 ETH.
  await expect(client.locator('.order-head .badge')).toHaveText('Awaiting funding')
  await client.getByRole('button', { name: 'Fund milestone' }).click()
  await client.getByRole('button', { name: 'Fund 0.04 ETH' }).click()
  await expect(client.locator('.milestone .badge')).toHaveText('In progress')
  await expect(client.locator('.order-head .badge')).toHaveText('In progress')

  // The contractor delivers a file; its fingerprint is recorded on-chain.
  const sellerBefore = await balanceOf(account('lena_brandt').wallet_address)
  await expect(seller.locator('.milestone .badge')).toHaveText('In progress')
  await seller.getByRole('button', { name: 'Deliver work' }).click()
  await seller.getByLabel('Message to the client').fill('Vector logo in two colours, SVG and PNG.')
  await seller.getByLabel('File').setInputFiles({
    name: 'logo.svg',
    mimeType: 'image/svg+xml',
    buffer: Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg"><!-- ${Date.now()} --></svg>`),
  })
  await seller.getByRole('button', { name: 'Deliver', exact: true }).click()
  await expect(seller.locator('.milestone .badge')).toHaveText('Delivered')

  // The client sees the delivery, chats, approves; the payment reaches the contractor.
  await expect(client.locator('.deliverable')).toContainText('recorded on-chain')
  await client.getByLabel('Message', { exact: true }).fill('Love it, thank you!')
  await client.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(seller.locator('.message').last()).toContainText('Love it, thank you!')
  await client.getByRole('button', { name: 'Approve and release payment' }).click()
  await expect(client.locator('.order-head .badge')).toHaveText('Completed')
  const sellerAfter = await balanceOf(account('lena_brandt').wallet_address)
  expect(sellerAfter - sellerBefore > 39n * 10n ** 15n).toBe(true) // 0.04 ETH minus the delivery transaction's gas

  // Both sides can now review each other.
  await client.getByRole('radio', { name: '5 stars' }).click()
  await client.getByPlaceholder('Share details (optional)').fill('Fast and exactly what I asked for.')
  await client.getByRole('button', { name: 'Submit review' }).click()
  await expect(client.locator('.review').first()).toContainText('Fast and exactly what I asked for.')
  await expect(seller.getByRole('heading', { name: /How was working with/ })).toBeVisible()
})

test('dispute → jurors commit and reveal → ruling pays out', async ({ browser }) => {
  test.setTimeout(600_000)
  const client = await signInAs(browser, 'daniel_okafor')

  // The seeded order with Hana has a delivery waiting for review. The client disputes it.
  await client.goto('/orders?state=active')
  await client.getByRole('link', { name: /I will paint a book cover illustration/ }).click()
  await client.getByRole('button', { name: 'Open a dispute' }).click()
  await expect(client.getByRole('dialog').getByText('0.01 ETH')).toBeVisible()
  const clientBefore = await balanceOf(account('daniel_okafor').wallet_address)
  await client.getByRole('button', { name: 'Open dispute' }).click()
  await expect(client.locator('.order-head .badge')).toHaveText('In dispute')
  await client.getByRole('link', { name: 'View the dispute →' }).click()
  await expect(client.locator('.order-head .badge')).toHaveText('Jurors voting')
  const disputeUrl = client.url()

  // Evidence from the client, recorded on-chain.
  await client.getByLabel('Title').fill('Brief asked for a sunrise')
  await client.getByLabel('What does it show?').fill('The delivered cover shows a night scene.')
  await client.getByLabel('File').setInputFiles({ name: 'brief.txt', mimeType: 'text/plain', buffer: Buffer.from(`brief ${Date.now()}`) })
  await client.getByRole('button', { name: 'Submit evidence' }).click()
  await expect(client.locator('.deliverable', { hasText: 'Brief asked for a sunrise' })).toContainText('on-chain')

  // Three seats were drawn (stake-weighted, so one juror can hold two). Each drawn juror signs in, reads the
  // case and commits a hidden vote.
  const jurorNames = [...new Set(await client.locator('.jurors .user-name').allTextContents())]
  expect(jurorNames.length).toBeGreaterThanOrEqual(2)
  const jurors: Page[] = []
  for (const name of jurorNames) {
    const page = await signInAs(browser, accounts.find((a) => a.name === name)!.username)
    await page.goto(disputeUrl)
    await expect(page.getByRole('heading', { name: 'Your vote' })).toBeVisible()
    await page.getByLabel('Refund the client').check()
    await page.getByRole('button', { name: 'Commit vote' }).click()
    await expect(page.getByText('Your vote is committed')).toBeVisible()
    jurors.push(page)
  }

  // When voting closes (by the clock: no event announces it), all three reveal at once. Reloading while
  // waiting keeps the test independent of how the browser throttles background tabs.
  await Promise.all(
    jurors.map(async (page) => {
      const reveal = page.getByRole('button', { name: /^Reveal vote/ })
      await expect(async () => {
        if (!(await reveal.isVisible())) await page.reload()
        await expect(reveal).toBeVisible({ timeout: 8_000 })
      }).toPass({ timeout: 180_000, intervals: [2_000] })
      await reveal.click()
      await expect(page.getByText('You voted: Refund the client.')).toBeVisible({ timeout: 60_000 })
    }),
  )

  // After the appeal window the ruling is executed (by the keeper, or by anyone from this page).
  const final = client.getByText('Final ruling: Refund the client.')
  const executeNow = client.getByRole('button', { name: 'Execute it now' })
  await expect(async () => {
    if (!(await final.or(executeNow).isVisible())) await client.reload()
    await expect(final.or(executeNow)).toBeVisible({ timeout: 8_000 })
  }).toPass({ timeout: 240_000, intervals: [2_000] })
  if (await executeNow.isVisible()) await executeNow.click().catch(() => undefined)
  await expect(final).toBeVisible({ timeout: 60_000 })
  const clientAfter = await balanceOf(account('daniel_okafor').wallet_address)
  // The 0.09 ETH milestone came back; the 0.01 ETH arbitration fee and some gas were spent since `clientBefore`.
  expect(clientAfter - clientBefore > 7n * 10n ** 16n).toBe(true)

  // The order reflects the ruling.
  await client.goto('/orders?state=all')
  await client.getByRole('link', { name: /I will paint a book cover illustration/ }).click()
  await expect(client.locator('.milestone .badge')).toHaveText('Resolved by jury')
})
