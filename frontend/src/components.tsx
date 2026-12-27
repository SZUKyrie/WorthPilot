import { Alert, Button, Card, Descriptions, Drawer, Empty, Space, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import type { Comparison, Evidence, Report } from './types';

const { Text } = Typography;

export const statuses: Record<string, { label: string; color: string }> = {
  queued: { label: 'Waiting for worker', color: 'default' },
  running: { label: 'Running', color: 'processing' },
  waiting_for_input: { label: 'Clarification needed', color: 'warning' },
  succeeded: { label: 'Completed', color: 'success' },
  partial: { label: 'Completed · Some information unknown', color: 'warning' },
  blocked: { label: 'Configuration or authorization blocked', color: 'error' },
  failed: { label: 'Failed', color: 'error' },
  cancelled: { label: 'Cancelled', color: 'default' },
  passed: { label: 'Meets requirements', color: 'success' },
  failed_check: { label: 'Does not meet requirements', color: 'error' },
  unknown: { label: 'Insufficient evidence', color: 'warning' },
};

const conditions = { new: 'New', used: 'Used', refurbished: 'Refurbished', unknown: 'Condition unknown' };
export const dateTime = (value: string) => new Date(value).toLocaleString('en-US', { hour12: false });
export const amount = (value: string | null, currency = 'USD') => value === null ? 'Unknown' : `${value} ${currency}`;
export const capacity = (value: number | null) => value === null ? 'Unknown' : `${value} GB`;

export function StatusTag({ status, check = false }: { status: string; check?: boolean }) {
  const entry = statuses[check && status === 'failed' ? 'failed_check' : status] ?? { label: status, color: 'default' };
  return <Tag color={entry.color}>{entry.label}</Tag>;
}

export function ModeTags({ dataMode, modelMode }: { dataMode: string; modelMode: string }) {
  return <Space size={4} wrap>
    <Tag color={dataMode === 'demo' ? 'gold' : 'blue'}>Data: {dataMode === 'demo' ? 'demo · Fictional products' : 'live · Authorized sources'}</Tag>
    <Tag color={modelMode === 'scripted' ? 'default' : 'purple'}>Model: {modelMode === 'scripted' ? 'scripted · Fixed rules' : 'live · Actual model'}</Tag>
  </Space>;
}

export function ComparisonView({ report, onEvidence }: { report: Report; onEvidence: (identifier: string) => void }) {
  const primary = report.recommended_ids.map(identifier => report.comparisons.find(result => result.candidate.candidate_id === identifier)!);
  const stale = report.comparisons.some(result => Date.now() - new Date(result.collected_at).getTime() > 15 * 60 * 1000);
  const columns: ColumnsType<Comparison> = [
    { title: 'Product / variant identity', key: 'identity', width: 230, render: (_, result) => <>
      <strong>{result.candidate.title ?? `${result.candidate.brand ?? 'Brand unknown'} ${result.candidate.model ?? 'Model unknown'}`}</strong>
      <div className="subtle">{conditions[result.candidate.condition]} · {capacity(result.candidate.ram_gb)} / {capacity(result.candidate.storage_gb)}</div>
      <div className="mono subtle">{result.candidate.offer.variant_id ?? 'Variant ID not provided'}</div>
      {result.candidate.offer.seller && <div className="subtle">Seller: {result.candidate.offer.seller}</div>}
    </> },
    { title: 'Price and fees', key: 'cost', width: 240, render: (_, result) => <>
      <strong>{amount(result.candidate.offer.price, result.candidate.offer.currency)}</strong>
      <div className="subtle">Shipping {amount(result.candidate.offer.shipping, result.candidate.offer.currency)} / Tax {amount(result.candidate.offer.tax, result.candidate.offer.currency)}</div>
      <div className="subtle">Other fees {amount(result.candidate.offer.other_fees, result.candidate.offer.currency)}</div>
      <div className="subtle">Known subtotal {amount(result.known_subtotal, result.candidate.offer.currency)} · {result.total_complete ? 'All costs included' : 'Not the full delivered price'}</div>
      {result.affiliate_disclosure && <div className="affiliate-note">{result.affiliate_disclosure}</div>}
    </> },
    { title: 'Requirement checks', key: 'checks', width: 330, render: (_, result) => <>
      <StatusTag status={result.status} check />
      <ul className="check-list">{result.checks.map(check => <li key={check.field}>
        <span className={`check-dot ${check.status}`} aria-label={statuses[check.status === 'failed' ? 'failed_check' : check.status].label} />{check.reason}
      </li>)}</ul>
    </> },
    { title: 'Evidence', key: 'evidence', width: 145, render: (_, result) => <>
      <Button type="link" onClick={() => onEvidence(result.evidence_ids[0])}>View evidence</Button>
      <div className="subtle">{dateTime(result.collected_at)}</div>
      {result.candidate.offer.url && <a href={result.candidate.offer.url} target="_blank" rel="noopener noreferrer">Original listing ↗</a>}
    </> },
  ];
  return <section aria-label="Decision report" className="report-section">
    <div className="section-heading"><div><span className="eyebrow">DECISION REPORT / REV {report.revision}</span><h2>Recommendations and comparison</h2></div><ModeTags dataMode={report.data_mode} modelMode={report.model_mode} /></div>
    <Alert type={primary.length ? 'success' : 'warning'} title={report.summary} showIcon />
    <p className="subtle">Source text and older reports may retain their original language.</p>
    {report.data_mode === 'live' && <p className="subtle">A live catalog response does not verify the seller or a low price. Before buying, check exactly what is included, its condition, delivery terms and return policy. Do not pay based on the lowest listed price alone.</p>}
    {stale && <Alert type="warning" showIcon title="Historical quotes are older than the 15-minute display validity window" description="These checks reflect the evidence collected at the time, not current prices or stock. Submitting again retrieves fresh evidence and uses a new model-call budget." />}
    <div className="primary-grid">{primary.map((result, index) => <Card key={result.candidate.candidate_id} className="primary-card">
      <div className="candidate-number">Candidate 0{index + 1}<StatusTag status="passed" /></div>
      <h3>{result.candidate.title ?? `${result.candidate.brand ?? ''} ${result.candidate.model ?? 'Model unknown'}`}</h3>
      <p>{capacity(result.candidate.ram_gb)} memory · {capacity(result.candidate.storage_gb)} storage · {conditions[result.candidate.condition]}</p>
      <div className="candidate-price">{amount(result.candidate.offer.price, result.candidate.offer.currency)}<span>Listed price · Seller claim, not independently verified</span></div>
      {result.affiliate_disclosure && <p className="affiliate-note">{result.affiliate_disclosure}</p>}
      <Button block onClick={() => onEvidence(result.evidence_ids[0])}>Check recommendation evidence ↗</Button>
    </Card>)}</div>
    <p className="subtle">Ranking: {report.ranking_explanation}</p>
    {report.request.include_experiences && <Card title="Public Xiaohongshu experiences · Separate from price and specification evidence">
      <Alert type={report.experience_status === 'collected' ? 'info' : 'warning'} showIcon
        title={report.experience_status === 'collected' ? 'Subjective author claims only; not independently verified or confirmed to match a recommended SKU'
          : report.experience_status === 'empty' ? 'No matching excerpts were retrieved; this does not mean there are no risks'
          : 'Experience research is incomplete. Check the report limitations and source configuration; no notes have been invented.'}
        description="These excerpts are not used to verify requirements such as memory, storage or price, and do not change the completed model recommendation." />
      {(report.experience_notes ?? []).map(note => <section key={note.evidence_id}>
        <h4><a href={note.source_url} target="_blank" rel="noopener noreferrer">{note.title || 'Public note'} ↗</a></h4>
        <blockquote>{note.excerpt}</blockquote>
        <p className="subtle">Matched terms: {note.matched_terms.join(', ')} · Retrieved: {dateTime(note.observed_at)}</p>
        <Space wrap>{note.mentioned_topics.map(topic => <Tag key={topic}>Topic: {topic} (keyword match)</Tag>)}</Space>
        <p className="mono subtle">Evidence {note.evidence_id}</p>
      </section>)}
    </Card>}
    <details className="comparison-disclosure" open={!primary.length} key={`${report.revision}:${report.created_at}`}>
      <summary><span>Compare all candidates · {report.comparisons.length}</span><span className="disclosure-hint">{report.comparisons.filter(result => result.status === 'passed').length} meet requirements · {report.comparisons.filter(result => result.status === 'failed').length} do not meet requirements · {report.comparisons.filter(result => result.status === 'unknown').length} have unknown information</span></summary>
      <div className="disclosure-body"><p className="subtle">{report.request.budget_basis === 'item' ? 'Item-price budget' : 'Total-cost budget'} ≤ {amount(report.request.budget, report.request.currency ?? undefined)} · Expand to review each requirement and its evidence.</p>
      <Table<Comparison> columns={columns} dataSource={report.comparisons} rowKey={result => result.candidate.candidate_id}
        pagination={false} scroll={{ x: 940 }} locale={{ emptyText: <Empty description="No candidates returned. No products were invented and the search was not broadened." /> }} />
      </div>
    </details>
    <details className="limitations"><summary>Scope and limitations · Read before deciding</summary><ul>{report.limitations.map(line => <li key={line}>{line}</li>)}</ul></details>
  </section>;
}

export function EvidenceDrawer({ evidence, onClose }: { evidence: Evidence | undefined; onClose: () => void }) {
  return <Drawer title="Evidence details · Traceable facts" open={!!evidence} onClose={onClose} size={580}>
    {evidence && <>
      <Alert type={evidence.data_mode === 'demo' ? 'warning' : 'info'} title={evidence.summary} showIcon />
      <p className="subtle">Source text and older reports may retain their original language.</p>
      <Descriptions column={1} size="small" className="evidence-meta" items={[
        { key: 'id', label: 'Evidence ID', children: <Text code>{evidence.evidence_id}</Text> },
        { key: 'source', label: 'Source type', children: evidence.source_kind === 'synthetic' ? 'Constructed data / synthetic / CC0-1.0' : evidence.source_kind === 'shop_public_catalog' ? 'Official Shop anonymous read-only catalog / Merchant claims' : evidence.source_kind === 'jd_authorized' ? 'Official JD Union experimental API / Exact SKU' : 'Authorized eBay API fields' },
        { key: 'seller', label: 'Seller', children: evidence.facts.offer.seller ?? 'Not provided' },
        { key: 'excerpts', label: 'Original specification excerpts', children: Object.entries(evidence.facts.source_excerpts ?? {}).map(([field, excerpt]) => <p key={field}><Text code>{field}</Text> {excerpt}</p>) },
        { key: 'entity', label: 'Source product ID', children: evidence.source_entity_id },
        { key: 'variant', label: 'SKU / variant ID', children: evidence.facts.offer.variant_id ?? 'Unknown' },
        { key: 'market', label: 'Applicable market', children: evidence.market },
        { key: 'time', label: 'Retrieved at', children: dateTime(evidence.collected_at) },
        { key: 'expires', label: 'Evidence valid until', children: dateTime(evidence.expires_at) },
        { key: 'tool', label: 'Tool execution ID', children: <Text code>{evidence.tool_execution_id}</Text> },
        { key: 'link', label: 'Original link', children: evidence.source_url ? <a href={evidence.source_url} target="_blank" rel="noopener noreferrer">Open source ↗</a> : 'Demo products have no real merchant link' },
      ]} />
      <h3>Tool-normalized facts</h3><p className="subtle">null means unknown. Seller-provided fields are not independently verified. Evidence references are retained for each field.</p>
      <pre className="facts-json">{JSON.stringify(evidence.facts, null, 2)}</pre>
    </>}
  </Drawer>;
}
