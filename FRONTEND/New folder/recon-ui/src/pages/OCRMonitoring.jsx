import { useEffect, useState } from 'react';
import {
  Alert, Box, Button, Card, CardContent, Chip, CircularProgress, Divider, Stack, Table,
  TableBody, TableCell, TableContainer, TableHead, TableRow, Typography,
} from '@mui/material';
import PageHeader from '../components/PageHeader';
import StatCard from '../components/StatCard';
import { fetchOCRMonitoring } from '../api/monitoring';

const REFRESH_MS = 3000;

function formatBytes(bytes) {
  if (bytes == null || !Number.isFinite(Number(bytes))) return '—';
  const value = Number(bytes);
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTime(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString();
}

function eventDetail(event) {
  if (event.page) return `Page ${event.page}${event.lines ? ` · ${event.lines} lines` : ''}`;
  if (event.reason) return event.reason.replaceAll('_', ' ');
  if (event.store) return `Saved to ${event.store}`;
  if (event.pages) return `${event.pages} pages · ${event.seconds ?? 0}s`;
  if (event.bytes) return `${formatBytes(event.bytes)} loaded`;
  if (event.error_type) return event.error_type;
  return '—';
}

function WorkerTable({ workers }) {
  if (workers.length === 0) {
    return <Typography color="text.secondary">No worker heartbeats have been received yet.</Typography>;
  }

  return (
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Worker</TableCell>
            <TableCell>Status / current job</TableCell>
            <TableCell>CPU</TableCell>
            <TableCell>Worker RAM</TableCell>
            <TableCell>System RAM</TableCell>
            <TableCell>GPU</TableCell>
            <TableCell>Last heartbeat</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {workers.map((worker) => (
            <TableRow key={worker.worker_id}>
              <TableCell>
                <Typography variant="body2" fontWeight={600}>{worker.worker_id}</Typography>
                <Typography variant="caption" color="text.secondary">{worker.host || 'Host unavailable'}</Typography>
              </TableCell>
              <TableCell>
                <Chip
                  size="small"
                  label={worker.stale ? 'Stale' : worker.status || 'Unknown'}
                  color={worker.stale || worker.status === 'failed'
                    ? 'error'
                    : worker.status === 'retrying'
                      ? 'warning'
                      : worker.status === 'processing'
                        ? 'primary'
                        : 'success'}
                  sx={{ textTransform: 'capitalize', mb: worker.current_job_id ? 0.5 : 0 }}
                />
                {worker.current_job_id && (
                  <Typography variant="caption" display="block">
                    Job {worker.current_job_id}
                    {worker.job_started_at ? ` · since ${formatTime(worker.job_started_at)}` : ''}
                  </Typography>
                )}
                {worker.current_document_id && (
                  <Typography variant="caption" color="text.secondary" display="block">
                    Document {worker.current_document_id}
                  </Typography>
                )}
              </TableCell>
              <TableCell>{worker.cpu_percent == null ? '—' : `${Number(worker.cpu_percent).toFixed(1)}%`}</TableCell>
              <TableCell>{formatBytes(worker.process_memory_bytes)}</TableCell>
              <TableCell>
                {worker.system_memory_percent == null
                  ? '—'
                  : `${Number(worker.system_memory_percent).toFixed(1)}%`}
              </TableCell>
              <TableCell>
                {worker.gpu?.available
                  ? worker.gpu.devices.map((device) => (
                    <Typography key={device.index} variant="caption" display="block">
                      {device.name}: {device.utilization_percent}% · {formatBytes(device.memory_used_bytes)}
                    </Typography>
                  ))
                  : worker.gpu?.reason || 'Not reported'}
              </TableCell>
              <TableCell>{formatTime(worker.last_seen_at)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function EventTable({ events }) {
  if (events.length === 0) {
    return <Typography color="text.secondary">No OCR events have been recorded yet.</Typography>;
  }

  return (
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Time</TableCell>
            <TableCell>Event</TableCell>
            <TableCell>Job</TableCell>
            <TableCell>Worker</TableCell>
            <TableCell>Details</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {events.map((event) => (
            <TableRow key={event.stream_id}>
              <TableCell>{formatTime(event.timestamp)}</TableCell>
              <TableCell><Chip size="small" variant="outlined" label={event.event} /></TableCell>
              <TableCell>{event.job_id || '—'}</TableCell>
              <TableCell>{event.worker_id || event.component || '—'}</TableCell>
              <TableCell>{eventDetail(event)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

export default function OCRMonitoring() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    let active = true;
    let timer;
    let controller;

    const poll = async () => {
      controller = new AbortController();
      setRefreshing(true);
      try {
        const next = await fetchOCRMonitoring(controller.signal);
        if (active) {
          setData(next);
          setError('');
        }
      } catch (requestError) {
        if (active && requestError.name !== 'AbortError') {
          setError(requestError.message || 'Could not load OCR monitoring data.');
        }
      } finally {
        if (active) {
          setRefreshing(false);
          timer = window.setTimeout(poll, REFRESH_MS);
        }
      }
    };

    poll();
    return () => {
      active = false;
      window.clearTimeout(timer);
      controller?.abort();
    };
  }, [refreshKey]);

  const queue = data?.queue;
  const activeWorkers = data?.workers?.filter((worker) => !worker.stale).length ?? 0;
  const consumerCount = queue?.consumers?.length ?? 0;

  return (
    <>
      <PageHeader
        title="OCR Monitoring"
        subtitle="Live Redis queue, PaddleOCR workers, resource usage, processing events, and alerts."
        actions={(
          <Button
            variant="outlined"
            onClick={() => setRefreshKey((value) => value + 1)}
            disabled={refreshing}
          >
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </Button>
        )}
      />

      {error && <Alert severity={data ? 'warning' : 'error'} sx={{ mb: 2 }}>{error}</Alert>}
      {!data && !error && <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}><CircularProgress /></Box>}
      {data && (
        <>
          <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 2 }}>
            <Chip size="small" color={error ? 'warning' : 'success'} label={error ? 'Data may be stale' : 'Live'} />
            <Typography variant="caption" color="text.secondary">
              Refreshes every {data.refresh_interval_seconds || 3}s · Updated {formatTime(data.generated_at)}
            </Typography>
          </Stack>

          <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', sm: 'repeat(2, 1fr)', lg: 'repeat(4, 1fr)' }, mb: 3 }}>
            <StatCard
              label="Queue backlog"
              value={queue?.backlog ?? 0}
              sub={`${queue?.pending_jobs ?? 0} pending · ${queue?.lag_known ? queue.lag : 'unknown'} lag`}
              color={(queue?.backlog ?? 0) >= (data.thresholds?.queue_backlog_jobs ?? 20) ? 'warning.main' : undefined}
            />
            <StatCard label="Active workers" value={activeWorkers} sub={`${data.workers?.length ?? 0} recently registered`} />
            <StatCard label="Redis consumers" value={consumerCount} sub="Consumer-group members" />
            <StatCard label="Active alerts" value={data.alerts?.length ?? 0} sub="Dashboard notifications" color={data.alerts?.length ? 'error.main' : undefined} />
          </Box>

          <Card sx={{ mb: 3 }}>
            <CardContent>
              <Stack direction={{ xs: 'column', sm: 'row' }} justifyContent="space-between" spacing={1} sx={{ mb: 2 }}>
                <Box>
                  <Typography variant="h6">Alerts</Typography>
                  <Typography variant="caption" color="text.secondary">
                    Stuck jobs: {Math.round((data.thresholds?.stuck_job_seconds ?? 600) / 60)} min ·
                    stale worker: {data.thresholds?.stale_worker_seconds ?? 30}s ·
                    queue backlog: {data.thresholds?.queue_backlog_jobs ?? 20} jobs
                  </Typography>
                </Box>
              </Stack>
              {data.alerts?.length
                ? <Stack spacing={1}>{data.alerts.map((alert) => (
                  <Alert key={alert.id} severity={alert.severity === 'critical' ? 'error' : 'warning'}>
                    <Typography fontWeight={600}>{alert.title}</Typography>
                    <Typography variant="body2">{alert.message}</Typography>
                  </Alert>
                ))}</Stack>
                : <Alert severity="success">No active OCR monitoring alerts.</Alert>}
            </CardContent>
          </Card>

          <Card sx={{ mb: 3 }}>
            <CardContent>
              <Typography variant="h6" sx={{ mb: 2 }}>Workers and system usage</Typography>
              <WorkerTable workers={data.workers ?? []} />
            </CardContent>
          </Card>

          <Card sx={{ mb: 3 }}>
            <CardContent>
              <Typography variant="h6" sx={{ mb: 2 }}>Redis queue and consumers</Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
                Jobs waiting longer than 7 days are marked failed; events and dead-letter history older than 7 days are removed automatically.
              </Typography>
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} divider={<Divider flexItem orientation="vertical" />}>
                <Typography variant="body2">Stream entries: <strong>{queue?.stream_length ?? 0}</strong></Typography>
                <Typography variant="body2">Pending deliveries: <strong>{queue?.pending_jobs ?? 0}</strong></Typography>
                <Typography variant="body2">Undelivered lag: <strong>{queue?.lag_known ? queue.lag : 'Unknown'}</strong></Typography>
                <Typography variant="body2">Stuck pending: <strong>{queue?.stuck_pending?.length ?? 0}</strong></Typography>
              </Stack>
              <Box sx={{ mt: 2 }}>
                {consumerCount > 0 ? (
                  <TableContainer>
                    <Table size="small">
                      <TableHead><TableRow><TableCell>Consumer</TableCell><TableCell>Pending</TableCell><TableCell>Idle</TableCell></TableRow></TableHead>
                      <TableBody>{queue.consumers.map((consumer) => (
                        <TableRow key={consumer.name}>
                          <TableCell>{consumer.name}</TableCell>
                          <TableCell>{consumer.pending}</TableCell>
                          <TableCell>{consumer.idle_seconds}s</TableCell>
                        </TableRow>
                      ))}</TableBody>
                    </Table>
                  </TableContainer>
                ) : <Typography variant="body2" color="text.secondary">No Redis consumer group members reported.</Typography>}
              </Box>
            </CardContent>
          </Card>

          <Card>
            <CardContent>
              <Typography variant="h6" sx={{ mb: 2 }}>Recent OCR events</Typography>
              <EventTable events={data.events ?? []} />
            </CardContent>
          </Card>
        </>
      )}
    </>
  );
}
