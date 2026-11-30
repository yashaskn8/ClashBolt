import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './coverage'

async function assertNoSeriousA11yViolations(page: import('./coverage').Page) {
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze()
  const serious = results.violations.filter(
    (v) => v.impact === 'serious' || v.impact === 'critical',
  )
  expect(serious).toEqual([])
}

test('scope banner matches release profile, WCAG 2.2 AA clean, and 320px reflows cleanly', async ({
  page,
  request,
}) => {
  const profileResp = await request.get('/api/release-profile')
  expect(profileResp.status()).toBe(200)
  const profile = await profileResp.json()
  expect(profile.scope).toBe('SYNTHETIC_FIXTURE_ONLY')
  expect(profile.evidence_class).toBe('DEVELOPER_CONTROLLED')
  expect(profile.ai_enabled_by_default).toBe(false)

  await page.goto('/')
  const banner = page.getByTestId('release-profile-banner')
  await expect(banner).toBeVisible()
  await expect(banner).toContainText(profile.scope)
  await expect(banner).toContainText(profile.evidence_class)

  // Empty state a11y audit
  await assertNoSeriousA11yViolations(page)

  // Populated experiment state a11y audit
  await page.getByRole('button', { name: /Submit synthetic experiment/ }).click()
  await expect(page.getByText('SYNTHETIC ONLY')).toBeVisible()
  await assertNoSeriousA11yViolations(page)

  // Error state a11y audit (intercept /api/experiments -> 422 structured error)
  await page.route('**/api/experiments', async (route) => {
    if (route.request().method() === 'POST') {
      await route.fulfill({
        status: 422,
        contentType: 'application/json',
        body: JSON.stringify({
          code: 'validation_error',
          detail: 'Simulated validation error for accessibility verification',
          request_id: 'a11y-check',
        }),
      })
      return
    }
    await route.continue()
  })
  await page.getByRole('button', { name: /Submit synthetic experiment/ }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await assertNoSeriousA11yViolations(page)
  await page.unroute('**/api/experiments')

  // 320px narrow viewport reflow check (no horizontal overflow)
  await page.setViewportSize({ width: 320, height: 640 })
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }))
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth)
})
