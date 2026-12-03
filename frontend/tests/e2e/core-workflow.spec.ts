import { expect, test } from '@playwright/test';

test('a user can register, create a task, and complete it', async ({ page }) => {
  const email = `e2e-${Date.now()}-${Math.random().toString(16).slice(2)}@example.com`;

  await page.goto('/register');
  await page.getByLabel('Full name').fill('E2E User');
  await page.getByLabel('Email address').fill(email);
  await page.getByLabel('Password').fill('DailyHub-E2E-Password-2026');
  await page.getByRole('button', { name: 'Create account' }).click();

  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole('heading', { name: /Good (morning|afternoon|evening)/ })).toBeVisible();

  await page.getByRole('link', { name: 'Plan & Focus' }).click();
  await page.getByRole('button', { name: 'New task' }).click();
  await page.getByLabel('Task title').fill('Verify DailyHub workflow');
  await page.getByLabel('Description').fill('Created by the Playwright end-to-end test.');
  await page.getByLabel('Category').fill('Engineering');
  await page.getByRole('button', { name: 'Create task' }).click();

  const task = page.getByRole('article').filter({ hasText: 'Verify DailyHub workflow' });
  await expect(task).toBeVisible();
  await task.getByRole('checkbox', { name: 'Complete Verify DailyHub workflow' }).click();
  await expect(task.getByRole('heading', { name: 'Verify DailyHub workflow' })).toHaveClass(/line-through/);

  await page.getByRole('link', { name: 'Activity & Insights' }).click();
  await expect(page.getByRole('heading', { name: 'Activity & insights' })).toBeVisible();
});
