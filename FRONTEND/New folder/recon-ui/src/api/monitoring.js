import { API_BASE_URL } from './documents';

export async function fetchOCRMonitoring(signal) {
  const response = await fetch(`${API_BASE_URL}/admin/ocr/monitoring`, {
    credentials: 'include',
    signal,
  });
  if (!response.ok) {
    const detail = (await response.text()).trim();
    const error = new Error(detail || `Could not load OCR monitoring data (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}
