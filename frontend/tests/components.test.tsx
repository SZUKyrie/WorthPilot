import { fireEvent, render, screen, within } from '@testing-library/react';
import { ComparisonView, dateTime, EvidenceDrawer, ModeTags, StatusTag } from '../src/components';
import { example } from '../src/App';
import type { Comparison, Evidence, Report } from '../src/types';

const comparison: Comparison = {
  candidate: {
    candidate_id: 'synthetic-test', brand: '虚构测试品牌', model: 'Demo', cpu: null,
    ram_gb: 16, storage_gb: 512, condition: 'new', field_sources: { ram_gb: 'test-evidence' },
    offer: { source: 'synthetic_catalog', source_item_id: 'test-item', variant_id: '16-512',
      market: 'EBAY_US', currency: 'USD', price: '749.99', shipping: null, tax: null,
      other_fees: null, url: null },
  },
  status: 'unknown', checks: [{ field: 'budget', status: 'unknown', reason: '运费未知，不能确认总预算', evidence_ids: ['test-evidence'] }],
  evidence_ids: ['test-evidence'], known_subtotal: '749.99', total_complete: false,
  collected_at: '2026-12-23T00:00:00Z',
};
const report: Report = {
  revision: 1, data_mode: 'demo', model_mode: 'scripted', request: { ...example, budget_basis: 'total' },
  comparisons: [comparison], recommended_ids: [], summary: '没有满足全部硬条件的候选',
  ranking_explanation: '只排序通过候选', limitations: ['虚构数据'], created_at: '2026-12-23T00:00:00Z',
};

test('data and model modes remain independent', () => {
  render(<ModeTags dataMode="demo" modelMode="live" />);
  expect(screen.getByText('Data: demo · Fictional products')).toBeVisible();
  expect(screen.getByText('Model: live · Actual model')).toBeVisible();
});

test('dates use en-US presentation without changing the runtime time zone', () => {
  const locale = vi.spyOn(Date.prototype, 'toLocaleString');
  const timestamp = '2026-12-23T08:30:00Z';
  const formatted = dateTime(timestamp);
  expect(locale).toHaveBeenCalledExactlyOnceWith('en-US', { hour12: false });
  expect(formatted).toBe(new Date(timestamp).toLocaleString('en-US', { hour12: false }));
  locale.mockRestore();
});

test('unknown costs are visible and not presented as recommendations', () => {
  const onEvidence = vi.fn();
  render(<ComparisonView report={report} onEvidence={onEvidence} />);
  expect(screen.getByText('运费未知，不能确认总预算')).toBeVisible();
  expect(screen.getByText(/Not the full delivered price/)).toBeVisible();
  expect(screen.getByText('Source text and older reports may retain their original language.')).toBeVisible();
  expect(screen.getByText(report.summary)).toBeVisible();
  expect(screen.queryByText('Meets requirements')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Check recommendation evidence/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'View evidence' }));
  expect(onEvidence).toHaveBeenCalledWith('test-evidence');
});

test('cancelled and blocked statuses are explicit', () => {
  render(<><StatusTag status="cancelled" /><StatusTag status="blocked" /></>);
  expect(screen.getByText('Cancelled')).toBeVisible();
  expect(screen.getByText('Configuration or authorization blocked')).toBeVisible();
});

test('evidence drawer identifies synthetic data and exposes traceability', () => {
  const evidence: Evidence = {
    evidence_id: 'test-evidence', run_id: 'test-run', source_kind: 'synthetic', source_entity_id: 'test-item',
    source_url: null, collected_at: '2026-12-23T00:00:00Z', expires_at: '2026-12-23T00:15:00Z',
    market: 'EBAY_US', data_mode: 'demo', tool_execution_id: 'test-run:details:test-item',
    facts: comparison.candidate, summary: '自行构造的演示数据，不是真实商家报价',
  };
  render(<EvidenceDrawer evidence={evidence} onClose={vi.fn()} />);
  const drawer = screen.getByRole('dialog');
  expect(within(drawer).getByText('自行构造的演示数据，不是真实商家报价')).toBeVisible();
  expect(within(drawer).getByText('Demo products have no real merchant link')).toBeVisible();
  expect(within(drawer).getByText('Source text and older reports may retain their original language.')).toBeVisible();
  expect(within(drawer).getByText('test-run:details:test-item')).toBeVisible();
});

test('Shop evidence exposes merchant SKU and literal specification excerpt', () => {
  const evidence: Evidence = {
    evidence_id: 'shop-evidence', run_id: 'shop-run', source_kind: 'shop_public_catalog',
    source_entity_id: 'shop-product', source_url: 'https://merchant.example/products/laptop?variant=123',
    collected_at: '2026-12-23T00:00:00Z', expires_at: '2026-12-23T00:15:00Z',
    market: 'SHOP_US', data_mode: 'live', tool_execution_id: 'shop-run:details:123',
    facts: { ...comparison.candidate, source_excerpts: { ram_gb: 'variant.description.plain: Memory: 16GB', storage_gb: '商家原文：存储 512GB' },
      offer: { ...comparison.candidate.offer, seller: 'Offline test seller', variant_id: 'gid://shopify/ProductVariant/123' } },
    summary: 'Shop 离线 UI 合同测试，不是真实商家报价',
  };
  render(<EvidenceDrawer evidence={evidence} onClose={vi.fn()} />);
  const drawer = screen.getByRole('dialog');
  expect(within(drawer).getByText('Official Shop anonymous read-only catalog / Merchant claims')).toBeVisible();
  expect(within(drawer).getByText('Offline test seller')).toBeVisible();
  expect(within(drawer).getByText('gid://shopify/ProductVariant/123')).toBeVisible();
  expect(within(drawer).getByText(/variant.description.plain: Memory: 16GB/, { selector: 'p' })).toBeVisible();
  expect(within(drawer).getByText(/商家原文：存储 512GB/, { selector: 'p' })).toBeVisible();
});

test('JD amounts remain CNY in cards, fees, totals and budget', () => {
  const candidate = { ...comparison.candidate,
    offer: { ...comparison.candidate.offer, source: 'jd_union', market: 'JD_CN', currency: 'CNY', shipping: '10.00' } };
  const result: Comparison = { ...comparison, candidate, status: 'passed' };
  render(<ComparisonView report={{ ...report, request: { ...report.request, market: 'JD_CN', currency: 'CNY' },
    comparisons: [result], recommended_ids: [candidate.candidate_id] }} onEvidence={vi.fn()} />);
  expect(screen.queryByText(/USD/)).not.toBeInTheDocument();
  expect(screen.getAllByText(/749.99 CNY/).length).toBeGreaterThan(1);
  expect(screen.getByText(/Shipping 10.00 CNY/)).not.toBeVisible();
  fireEvent.click(screen.getByText('Compare all candidates · 1'));
  expect(screen.getByText(/Shipping 10.00 CNY/)).toBeVisible();
});

test('recommendation details start folded, remain user-controlled, and reset for another report', () => {
  const result: Comparison = { ...comparison, status: 'passed' };
  const recommended: Report = { ...report, comparisons: [result], recommended_ids: [result.candidate.candidate_id] };
  const { rerender } = render(<ComparisonView report={recommended} onEvidence={vi.fn()} />);
  const summary = screen.getByText('Compare all candidates · 1');
  expect(summary.closest('details')).not.toHaveAttribute('open');
  expect(screen.getByRole('button', { name: /Check recommendation evidence/ })).toBeVisible();
  fireEvent.click(summary);
  expect(screen.getByRole('table')).toBeVisible();
  rerender(<ComparisonView report={{ ...recommended }} onEvidence={vi.fn()} />);
  expect(summary.closest('details')).toHaveAttribute('open');
  rerender(<ComparisonView report={{ ...recommended, revision: 2 }} onEvidence={vi.fn()} />);
  expect(screen.getByText('Compare all candidates · 1').closest('details')).not.toHaveAttribute('open');
  rerender(<ComparisonView report={report} onEvidence={vi.fn()} />);
  expect(screen.getByText('Compare all candidates · 1').closest('details')).toHaveAttribute('open');
  expect(screen.getByText('运费未知，不能确认总预算')).toBeVisible();
});

test('public note excerpts cannot masquerade as product specifications', () => {
  render(<ComparisonView report={{ ...report, request: { ...report.request, include_experiences: true,
    experience_terms: ['ThinkBook 14 G6'] }, experience_status: 'collected', experience_notes: [{
      evidence_id: 'xhs-note-test', note_id: 'a'.repeat(24), source_kind: 'xiaohongshu_public_note',
      trust: 'unverified_author_claim', usable_for_constraints: false, product_identity_verified: false,
      title: '离线 UI 笔记', excerpt: '作者说有发热，这是主观体验。',
      source_url: 'https://www.xiaohongshu.com/explore/' + 'a'.repeat(24),
      matched_terms: ['ThinkBook 14 G6'], mentioned_topics: ['发热'], observed_at: '2026-12-23T00:00:00Z',
    }] }} onEvidence={vi.fn()} />);
  expect(screen.getByText(/not independently verified or confirmed to match a recommended SKU/)).toBeVisible();
  expect(screen.getByRole('link', { name: '离线 UI 笔记 ↗' })).toBeVisible();
  expect(screen.getByText('作者说有发热，这是主观体验。')).toBeVisible();
  expect(screen.getByText(/These excerpts are not used to verify requirements/)).toBeVisible();
  expect(screen.getByText('Topic: 发热 (keyword match)')).toBeVisible();
});

test('English report labels preserve merchant product titles and older narrative text', () => {
  const result: Comparison = { ...comparison, status: 'passed', candidate: { ...comparison.candidate, title: '商家原始标题：测试商品' } };
  render(<ComparisonView report={{ ...report, comparisons: [result], recommended_ids: [result.candidate.candidate_id] }} onEvidence={vi.fn()} />);
  const region = screen.getByRole('region', { name: 'Decision report' });
  expect(within(region).getByRole('heading', { name: 'Recommendations and comparison' })).toBeVisible();
  expect(within(region).getByRole('heading', { name: result.candidate.title! })).toBeVisible();
  expect(within(region).getByText(report.summary)).toBeVisible();
  expect(within(region).getByText(`Ranking: ${report.ranking_explanation}`)).toBeVisible();
});
