import type { Locator } from '@playwright/test'

/** On the Photos page: select one photo with a right click, and delete it (row 156). */
export async function deletePhoto(photo: Locator): Promise<void> {
  const page = photo.page()
  await photo.click({ button: 'right' })
  await page.getByRole('button', { name: 'Delete', exact: true }).click()
  await page.getByRole('button', { name: 'Delete photo' }).click()
}
