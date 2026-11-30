import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './coverage'

test('accounts mode review console, AI kill switch toggle, and WCAG 2.2 AA audit', async ({
  page,
}) => {
  await page.goto('/')
  await expect(page.getByTestId('release-profile-banner')).toContainText('SYNTHETIC_FIXTURE_ONLY')
  await page.getByLabel('Account name').fill('browser.operator')
  await page.getByLabel('Account password').fill('browser-local-password-000')
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByText('Signed in: browser.operator (operator)')).toBeVisible()

  await expect(page.locator('#agent-planning').getByText(/Evidence class: DEVELOPER_CONTROLLED/))
    .toBeVisible()
  const activateBtn = page.getByRole('button', { name: 'Activate AI kill switch' })
  await activateBtn.click()
  await expect(page.getByText('Local AI kill switch: ACTIVE')).toBeVisible()
  const deactivateBtn = page.getByRole('button', { name: 'Deactivate AI kill switch' })
  await deactivateBtn.click()
  await expect(page.getByText('Local AI kill switch: INACTIVE')).toBeVisible()

  await page.getByRole('button', { name: 'Compare deterministic baselines' }).click()
  await expect(page.getByLabel('Last operation result')).toContainText('"strategies"')

  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze()
  const serious = results.violations.filter(
    (v) => v.impact === 'serious' || v.impact === 'critical',
  )
  expect(serious).toEqual([])
})
