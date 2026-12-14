import { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  LinearProgress,
  Paper,
  Stack,
  Step,
  StepLabel,
  Stepper,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  Typography,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import { displayDocumentStatus, fetchDocumentExtraction, getDocumentUrl } from '../api/documents';

const PIPELINE_STEPS = ['Uploaded & Queued', 'OCR & AI Extraction', 'Stored in PostgreSQL'];

function getActiveStep(status) {
  const normalized = (status || '').toLowerCase();
  if (normalized === 'done') return 3;
  if (normalized === 'processing') return 1;
  if (normalized === 'failed') return 1;
  return 0;
}

function formatDocType(docType) {
  if (!docType) return 'Pending classification';
  return docType.replace(/_/g, ' ');
}

function formatConfidence(value) {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—';
  return `${Math.round(value * 100)}%`;
}

function formatSource(source) {
  if (!source || !Array.isArray(source.bbox) || source.bbox.length < 4) return '—';
  const [x, y, w, h] = source.bbox.map((n) => Math.round(Number(n)));
  return `Page ${source.page} · [${x}, ${y}, ${w}, ${h}]`;
}

function formatFieldLabel(key) {
  return key
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export default function ExtractionDetailDialog({ documentRow, onClose }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [tab, setTab] = useState(0);

  const pdfId = documentRow?.pdf_id || null;

  const loadExtraction = useCallback(async (silent = false) => {
    if (!pdfId) return;
    if (!silent) setLoading(true);
    setError('');
    try {
      const result = await fetchDocumentExtraction(pdfId);
      setData(result);
    } catch (err) {
      setError(err.message || 'Could not load extraction output.');
    } finally {
      if (!silent) setLoading(false);
    }
  }, [pdfId]);

  useEffect(() => {
    if (!pdfId) {
      setData(null);
      setError('');
      setTab(0);
      return;
    }
    loadExtraction(false);
  }, [pdfId, loadExtraction]);

  // Auto-refresh every 3 seconds while the document is queued or processing.
  useEffect(() => {
    if (!pdfId) return undefined;
    const status = (data?.status || documentRow?.raw_status || '').toLowerCase();
    if (status === 'done' || status === 'failed') return undefined;

    const timer = setInterval(() => loadExtraction(true), 3000);
    return () => clearInterval(timer);
  }, [pdfId, data?.status, documentRow?.raw_status, loadExtraction]);

  const status = (data?.status || documentRow?.raw_status || 'uploaded').toLowerCase();
  const isInProgress = status === 'uploaded' || status === 'processing';
  const extraction = data?.extraction || null;
  const headerEntries = extraction?.headers
    ? Object.entries(extraction.headers).filter(([, field]) => field && field.value !== null && field.value !== undefined && field.value !== '')
    : [];
  const lineItems = Array.isArray(extraction?.line_items) ? extraction.line_items : [];

  return (
    <Dialog open={Boolean(documentRow)} onClose={onClose} fullWidth maxWidth="lg">
      <DialogTitle>
        <Stack direction="row" justifyContent="space-between" alignItems="center" spacing={2}>
          <Box sx={{ minWidth: 0 }}>
            <Typography variant="h6" noWrap>
              AI Extraction & OCR Progress
            </Typography>
            <Typography variant="body2" color="text.secondary" noWrap>
              {documentRow?.name || ''}
            </Typography>
          </Box>
          <Stack direction="row" spacing={1}>
            <Button
              size="small"
              variant="outlined"
              startIcon={<RefreshIcon />}
              onClick={() => loadExtraction(false)}
              disabled={loading || !pdfId}
            >
              Refresh
            </Button>
            {documentRow?.id && (
              <Button
                size="small"
                variant="outlined"
                component="a"
                href={getDocumentUrl(documentRow.id)}
                target="_blank"
                rel="noreferrer"
                endIcon={<OpenInNewIcon />}
              >
                Open PDF
              </Button>
            )}
          </Stack>
        </Stack>
      </DialogTitle>

      <DialogContent dividers>
        {!pdfId && (
          <Alert severity="info">
            This item is not linked to a stored PDF record yet, so OCR and structured extraction details are unavailable.
          </Alert>
        )}

        {pdfId && (
          <Stack spacing={2.5}>
            <Paper variant="outlined" sx={{ p: 2 }}>
              <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 1.5 }}>
                <Typography variant="subtitle2">Processing Progress</Typography>
                <Chip
                  size="small"
                  label={displayDocumentStatus(status)}
                  color={status === 'done' ? 'success' : status === 'failed' ? 'error' : 'info'}
                />
              </Stack>
              <Stepper activeStep={getActiveStep(status)} alternativeLabel>
                {PIPELINE_STEPS.map((label, idx) => (
                  <Step key={label} completed={status === 'done' || getActiveStep(status) > idx}>
                    <StepLabel error={status === 'failed' && idx === 1}>{label}</StepLabel>
                  </Step>
                ))}
              </Stepper>
              {isInProgress && (
                <Box sx={{ mt: 2 }}>
                  <LinearProgress />
                  <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.75 }}>
                    Waiting for PaddleOCR and Member 2 extraction worker… auto-refreshing every 3 seconds.
                  </Typography>
                </Box>
              )}
              {status === 'failed' && (
                <Alert severity="error" sx={{ mt: 2 }}>
                  {data?.error_message || 'OCR or extraction failed. Check ocr-worker logs for details.'}
                </Alert>
              )}
            </Paper>

            {error && <Alert severity="error">{error}</Alert>}

            {loading && !data && (
              <Box sx={{ py: 4, display: 'flex', justifyContent: 'center' }}>
                <CircularProgress size={28} />
              </Box>
            )}

            {data && (
              <>
                <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                  <Chip
                    label={`Type: ${formatDocType(data.doc_type || extraction?.document_type)}`}
                    color="primary"
                    variant="outlined"
                  />
                  {extraction && (
                    <>
                      <Chip
                        label={`Confidence: ${formatConfidence(extraction.overall_confidence)}`}
                        variant="outlined"
                      />
                      <Chip
                        label={`Line Items: ${lineItems.length}`}
                        variant="outlined"
                      />
                      <Chip
                        label={extraction.needs_review ? 'Needs Review' : 'Auto-Ready'}
                        color={extraction.needs_review ? 'warning' : 'success'}
                      />
                    </>
                  )}
                  {data.processed_at && (
                    <Chip
                      label={`Processed: ${new Date(data.processed_at).toLocaleString()}`}
                      variant="outlined"
                    />
                  )}
                </Stack>

                {extraction?.needs_review && Array.isArray(extraction.review_reasons) && extraction.review_reasons.length > 0 && (
                  <Alert severity="warning">
                    <strong>Review reasons:</strong> {extraction.review_reasons.join(' · ')}
                  </Alert>
                )}

                <Box sx={{ borderBottom: 1, borderColor: 'divider' }}>
                  <Tabs value={tab} onChange={(_, next) => setTab(next)}>
                    <Tab label={`Structured Output (${headerEntries.length} fields, ${lineItems.length} items)`} />
                    <Tab label="Raw OCR Text" />
                    <Tab label="Stored JSON (DB)" />
                  </Tabs>
                </Box>

                {tab === 0 && (
                  <Stack spacing={2.5}>
                    {!extraction && status === 'done' && (
                      <Alert severity="info">
                        OCR completed, but no structured Member 2 extraction object is stored for this older PDF. Upload a new PDF with the updated ocr-worker running to see structured fields and bounding boxes.
                      </Alert>
                    )}

                    {extraction && (
                      <>
                        <Box>
                          <Typography variant="subtitle2" sx={{ mb: 1 }}>
                            Extracted Header Fields
                          </Typography>
                          {headerEntries.length === 0 ? (
                            <Typography variant="body2" color="text.secondary">
                              No header fields extracted.
                            </Typography>
                          ) : (
                            <TableContainer component={Paper} variant="outlined">
                              <Table size="small">
                                <TableHead>
                                  <TableRow>
                                    <TableCell>Field</TableCell>
                                    <TableCell>Value</TableCell>
                                    <TableCell>Confidence</TableCell>
                                    <TableCell>Source Location (Page & BBox)</TableCell>
                                  </TableRow>
                                </TableHead>
                                <TableBody>
                                  {headerEntries.map(([key, field]) => (
                                    <TableRow key={key}>
                                      <TableCell sx={{ fontWeight: 500 }}>{formatFieldLabel(key)}</TableCell>
                                      <TableCell>{String(field.value)}</TableCell>
                                      <TableCell>{formatConfidence(field.confidence)}</TableCell>
                                      <TableCell sx={{ fontFamily: 'monospace', fontSize: 12 }}>
                                        {formatSource(field.source)}
                                      </TableCell>
                                    </TableRow>
                                  ))}
                                </TableBody>
                              </Table>
                            </TableContainer>
                          )}
                        </Box>

                        <Divider />

                        <Box>
                          <Typography variant="subtitle2" sx={{ mb: 1 }}>
                            Extracted Line Items
                          </Typography>
                          {lineItems.length === 0 ? (
                            <Typography variant="body2" color="text.secondary">
                              No line items extracted (expected for Bank Transfer Slips or documents without an item table).
                            </Typography>
                          ) : (
                            <TableContainer component={Paper} variant="outlined">
                              <Table size="small">
                                <TableHead>
                                  <TableRow>
                                    <TableCell>#</TableCell>
                                    <TableCell>Description</TableCell>
                                    <TableCell>SKU / Ref</TableCell>
                                    <TableCell>Unit</TableCell>
                                    <TableCell align="right">Qty</TableCell>
                                    <TableCell align="right">Unit Price</TableCell>
                                    <TableCell align="right">Line Total</TableCell>
                                    <TableCell>Conf</TableCell>
                                    <TableCell>Row Source (Page & BBox)</TableCell>
                                  </TableRow>
                                </TableHead>
                                <TableBody>
                                  {lineItems.map((item, index) => (
                                    <TableRow key={item.row_index ?? index}>
                                      <TableCell>{item.row_index ?? index + 1}</TableCell>
                                      <TableCell>{item.description?.value ?? '—'}</TableCell>
                                      <TableCell>{item.product_ref?.value ?? '—'}</TableCell>
                                      <TableCell>{item.unit?.value ?? '—'}</TableCell>
                                      <TableCell align="right">{item.quantity?.value ?? '—'}</TableCell>
                                      <TableCell align="right">{item.unit_price?.value ?? '—'}</TableCell>
                                      <TableCell align="right">{item.line_total?.value ?? '—'}</TableCell>
                                      <TableCell>{formatConfidence(item.row_confidence)}</TableCell>
                                      <TableCell sx={{ fontFamily: 'monospace', fontSize: 12 }}>
                                        {formatSource(item.source)}
                                      </TableCell>
                                    </TableRow>
                                  ))}
                                </TableBody>
                              </Table>
                            </TableContainer>
                          )}
                        </Box>
                      </>
                    )}
                  </Stack>
                )}

                {tab === 1 && (
                  <Paper
                    variant="outlined"
                    sx={{
                      p: 2,
                      bgcolor: '#f8fafc',
                      maxHeight: 420,
                      overflow: 'auto',
                      fontFamily: 'monospace',
                      fontSize: 12,
                      whiteSpace: 'pre-wrap',
                    }}
                  >
                    {data.extracted_text || 'No OCR text stored yet.'}
                  </Paper>
                )}

                {tab === 2 && (
                  <Paper
                    variant="outlined"
                    sx={{
                      p: 2,
                      bgcolor: '#0f172a',
                      color: '#e2e8f0',
                      maxHeight: 420,
                      overflow: 'auto',
                      fontFamily: 'monospace',
                      fontSize: 12,
                      whiteSpace: 'pre-wrap',
                    }}
                  >
                    {JSON.stringify(data.extracted_data || data, null, 2)}
                  </Paper>
                )}
              </>
            )}
          </Stack>
        )}
      </DialogContent>

      <DialogActions>
        <Button onClick={onClose} variant="contained">Close</Button>
      </DialogActions>
    </Dialog>
  );
}
