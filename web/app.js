const connection = document.querySelector('#connection');
const latestBox = document.querySelector('#seat-map');
const historyBox = document.querySelector('#history');
const form = document.querySelector('#filters');
const seatOptions = document.querySelector('#seat-options');
const labelText = {upright: 'Thẳng', slouching: 'Cúi', leaning: 'Nghiêng', unknown: 'Chưa xác định'};
let activeFilters = {};
let inFlight = false;
let lastLatestSnapshot = '';
let lastHistorySnapshot = '';
let lastSeatOptionsSnapshot = '';

function setText(selector, value) {
  document.querySelector(selector).textContent = value;
}

function formatTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : `${date.toLocaleString('vi-VN', {
    timeZone: 'Asia/Ho_Chi_Minh', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  })} GMT+7`;
}

function updateConnection(online) {
  connection.className = `connection ${online ? 'online' : 'offline'}`;
  connection.lastElementChild.textContent = online ? 'Backend đang hoạt động' : 'Mất kết nối backend';
  setText('#api-metric', online ? 'Online' : 'Offline');
  setText('#api-caption', online ? 'API phản hồi bình thường' : 'Không nhận được phản hồi từ API');
}

async function getJson(path) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch(path, {cache: 'no-store', signal: controller.signal});
    if (!response.ok) {
      const error = new Error(`HTTP ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return await response.json();
  } finally {
    clearTimeout(timeout);
  }
}

function updatePostureCounts(items) {
  const counts = {upright: 0, slouching: 0, leaning: 0, unknown: 0};
  for (const item of items) if (Object.hasOwn(counts, item.label)) counts[item.label] += 1;
  for (const [label, count] of Object.entries(counts)) {
    setText(`#count-${label}`, count);
    const meter = document.querySelector(`#count-${label}`).parentElement.querySelector('[role="meter"]');
    meter.setAttribute('aria-valuemax', Math.max(1, items.length));
    meter.setAttribute('aria-valuenow', count);
    document.querySelector(`#bar-${label}`).style.width = items.length ? `${count / items.length * 100}%` : '0%';
  }
  setText('#seat-count', items.length);
}

function renderSeats(items) {
  latestBox.replaceChildren();
  if (!items.length) {
    latestBox.innerHTML = '<div class="empty-state"><span class="empty-icon">⌁</span><strong>Chưa có sự kiện</strong><p>Vị trí sẽ xuất hiện khi backend nhận được dữ liệu tư thế.</p></div>';
    return;
  }
  for (const event of items) {
    const card = document.createElement('article');
    card.className = `seat-card posture-${event.label}`;
    const icon = document.createElement('span'); icon.className = 'seat-icon'; icon.textContent = 'S';
    const details = document.createElement('div'); details.className = 'seat-details';
    const name = document.createElement('strong'); name.textContent = event.seat_id;
    const state = document.createElement('span'); state.className = 'seat-state'; state.textContent = labelText[event.label] || event.label;
    details.append(name, state);
    const angle = document.createElement('span'); angle.className = 'seat-angle';
    angle.textContent = event.trunk_angle == null ? '—' : `${event.trunk_angle}°`;
    card.append(icon, details, angle);
    const time = document.createElement('span'); time.className = 'seat-time'; time.textContent = formatTime(event.ts);
    time.title = `${new Date(event.ts).toISOString()} UTC`;
    card.append(time);
    latestBox.append(card);
  }
}

function renderEvents(items) {
  historyBox.replaceChildren();
  if (!items.length) {
    historyBox.innerHTML = '<div class="empty-inline">Không có sự kiện phù hợp với bộ lọc.</div>';
    return;
  }
  for (const event of items.slice(0, 8)) {
    const row = document.createElement('article');
    row.className = `event-row posture-${event.label}`;
    const marker = document.createElement('span'); marker.className = 'event-marker';
    marker.textContent = event.label === 'upright' ? '↗' : event.label === 'slouching' ? '⌁' : event.label === 'leaning' ? '◒' : '?';
    const body = document.createElement('div'); body.className = 'event-body';
    const top = document.createElement('div'); top.className = 'event-topline';
    const label = document.createElement('strong'); label.textContent = labelText[event.label] || event.label;
    const seat = document.createElement('span'); seat.className = 'event-seat'; seat.textContent = event.seat_id;
    const timestamp = document.createElement('time'); timestamp.textContent = formatTime(event.ts);
    timestamp.title = `${new Date(event.ts).toISOString()} UTC`;
    top.append(label, seat, timestamp);
    const meta = document.createElement('div'); meta.className = 'event-meta';
    const angle = event.trunk_angle == null ? 'Chưa có góc thân' : `Góc thân ${event.trunk_angle}°`;
    meta.textContent = `${angle} · Tin cậy ${Math.round(Number(event.confidence) * 100)}%`;
    const track = document.createElement('div'); track.className = 'confidence-track';
    const fill = document.createElement('span');
    fill.style.width = `${Math.max(0, Math.min(100, Number(event.confidence) * 100))}%`;
    track.append(fill);
    body.append(top, meta, track); row.append(marker, body); historyBox.append(row);
  }
}

function utcParam(value) {
  if (!value) return '';
  return new Date(`${value}Z`).toISOString().replace(/\.\d{3}Z$/, 'Z');
}

async function refresh() {
  if (inFlight || document.hidden) return;
  inFlight = true;
  try {
    const query = new URLSearchParams();
    if (activeFilters.seat_id) query.set('seat_id', activeFilters.seat_id);
    if (activeFilters.from) query.set('from', utcParam(activeFilters.from));
    if (activeFilters.to) query.set('to', utcParam(activeFilters.to));
    query.set('limit', '100');
    const [latest, history] = await Promise.all([
      getJson('/api/events/latest'),
      getJson(`/api/events?${query}`),
    ]);
    const latestSnapshot = JSON.stringify(latest);
    if (latestSnapshot !== lastLatestSnapshot) {
      renderSeats(latest);
      lastLatestSnapshot = latestSnapshot;
    }
    updatePostureCounts(latest);
    const historySnapshot = JSON.stringify(history);
    if (historySnapshot !== lastHistorySnapshot) {
      renderEvents(history);
      lastHistorySnapshot = historySnapshot;
    }
    const seatOptionsSnapshot = JSON.stringify(latest.map(event => event.seat_id).sort());
    if (seatOptionsSnapshot !== lastSeatOptionsSnapshot) {
      seatOptions.replaceChildren();
      for (const seatId of JSON.parse(seatOptionsSnapshot)) {
        const option = document.createElement('option');
        option.value = seatId;
        seatOptions.append(option);
      }
      lastSeatOptionsSnapshot = seatOptionsSnapshot;
    }
    setText('#event-count', history.length);
    setText('#history-caption', `Hiển thị ${Math.min(history.length, 8)} / ${history.length} sự kiện gần đây`);
    updateConnection(true);
  } catch (error) {
    if (error.status >= 400 && error.status < 500) {
      updateConnection(true);
      setText('#history-caption', 'Bộ lọc không hợp lệ');
    } else {
      updateConnection(false);
      setText('#history-caption', 'Không tải được dữ liệu');
    }
    console.error(error);
  } finally {
    inFlight = false;
  }
}

form.addEventListener('submit', event => {
  event.preventDefault();
  const data = new FormData(form);
  activeFilters = {
    seat_id: data.get('seat_id').trim(),
    from: data.get('from'),
    to: data.get('to'),
  };
  if (activeFilters.from && activeFilters.to && utcParam(activeFilters.from) > utcParam(activeFilters.to)) {
    setText('#history-caption', 'Khoảng thời gian không hợp lệ: “Từ” phải trước “Đến”.');
    return;
  }
  refresh();
});

form.addEventListener('reset', () => {
  activeFilters = {};
  setTimeout(refresh, 0);
});

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});

refresh();
setInterval(refresh, 2000);

// ==========================================
// Live Camera Stream Integration
// ==========================================
const CAMERA_URL_STORAGE_KEY = 'classroom_posture_cam_url';
const cameraUrlInput = document.querySelector('#camera-url-input');
const cameraToggleBtn = document.querySelector('#camera-toggle-btn');
const cameraStreamImg = document.querySelector('#camera-stream-img');
const cameraPlaceholder = document.querySelector('#camera-placeholder');
const cameraStatus = document.querySelector('#camera-status');
const cameraStatusText = document.querySelector('#camera-status-text');
const cameraFpsBadge = document.querySelector('#camera-fps-badge');
const fpsVal = document.querySelector('#fps-val');

let isCameraStreaming = false;
let cameraHealthInterval = null;
let fpsPollInterval = null;

function setCameraStatus(state, message) {
  if (cameraStatus && cameraStatusText) {
    cameraStatus.className = `camera-status ${state}`;
    cameraStatusText.textContent = message;
  }
}

function reconnectCameraStream() {
  if (!isCameraStreaming || !cameraStreamImg || !cameraUrlInput) return;
  const baseUrl = (cameraUrlInput.value || '').trim();
  if (!baseUrl) return;
  const sep = baseUrl.includes('?') ? '&' : '?';
  cameraStreamImg.src = `${baseUrl}${sep}t=${Date.now()}`;
}

async function pollFps() {
  if (!isCameraStreaming || !cameraUrlInput) return;
  const url = (cameraUrlInput.value || '').trim();
  if (!url) return;
  try {
    const parsed = new URL(url);
    const statusUrl = new URL(parsed.pathname.includes('stream') ? '/status' : '/health', parsed.origin);
    if (parsed.searchParams.get('view') === 'raw') statusUrl.searchParams.set('view', 'raw');

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 800);
    const resp = await fetch(statusUrl, { signal: controller.signal });
    clearTimeout(timeoutId);

    if (resp.ok) {
      const data = await resp.json();
      const val = data.fps !== undefined ? data.fps : (data.streaming_fps !== undefined ? data.streaming_fps : null);
      if (val !== null && fpsVal && isCameraStreaming && cameraUrlInput.value.trim() === url) {
        fpsVal.textContent = Number(val).toFixed(1);
      }
    }
  } catch {
    // Non-blocking if endpoint does not support status/health JSON
  }
}

function checkCameraFrame() {
  if (!isCameraStreaming || !cameraStreamImg) return;
  if (cameraStreamImg.naturalWidth > 0) {
    setCameraStatus('live', 'Đang phát');
  }
}

function startCamera() {
  if (!cameraUrlInput || !cameraStreamImg) return;
  const url = (cameraUrlInput.value || '').trim();
  if (!url) {
    alert('Vui lòng nhập URL luồng camera (ví dụ: http://192.168.1.100/stream)');
    cameraUrlInput.focus();
    return;
  }
  try {
    localStorage.setItem(CAMERA_URL_STORAGE_KEY, url);
  } catch {
    // Ignore storage quota/permission errors
  }

  setCameraStatus('connecting', 'Đang kết nối...');
  if (cameraToggleBtn) {
    cameraToggleBtn.textContent = 'Dừng camera';
    cameraToggleBtn.classList.add('camera-btn-danger');
  }

  if (cameraPlaceholder) cameraPlaceholder.classList.add('hidden');
  cameraStreamImg.classList.remove('hidden');
  if (cameraFpsBadge) {
    cameraFpsBadge.classList.remove('hidden');
    if (fpsVal) fpsVal.textContent = '—';
  }

  // Assign src to initiate MJPEG stream fetch
  cameraStreamImg.onerror = () => {
    if (isCameraStreaming) {
      setCameraStatus('connecting', 'Mất kết nối, đang thử lại...');
      setTimeout(reconnectCameraStream, 3000);
    }
  };
  if (url.includes('localhost') || url.includes('127.0.0.1')) {
    cameraStreamImg.crossOrigin = 'anonymous';
  } else {
    cameraStreamImg.removeAttribute('crossorigin');
  }
  cameraStreamImg.src = url;
  isCameraStreaming = true;

  if (cameraHealthInterval) clearInterval(cameraHealthInterval);
  cameraHealthInterval = setInterval(checkCameraFrame, 500);

  if (fpsPollInterval) clearInterval(fpsPollInterval);
  fpsPollInterval = setInterval(pollFps, 1000);
  pollFps();
}

function stopCamera() {
  if (cameraHealthInterval) {
    clearInterval(cameraHealthInterval);
    cameraHealthInterval = null;
  }
  if (fpsPollInterval) {
    clearInterval(fpsPollInterval);
    fpsPollInterval = null;
  }
  if (cameraFpsBadge) {
    cameraFpsBadge.classList.add('hidden');
    if (fpsVal) fpsVal.textContent = '—';
  }
  if (!cameraStreamImg) return;
  cameraStreamImg.src = '';
  cameraStreamImg.classList.add('hidden');
  if (cameraPlaceholder) cameraPlaceholder.classList.remove('hidden');
  setCameraStatus('stopped', 'Đã tắt');
  if (cameraToggleBtn) {
    cameraToggleBtn.textContent = 'Kết nối camera';
    cameraToggleBtn.classList.remove('camera-btn-danger');
  }
  isCameraStreaming = false;
}

if (cameraToggleBtn) {
  cameraToggleBtn.addEventListener('click', () => {
    if (isCameraStreaming) {
      stopCamera();
    } else {
      startCamera();
    }
  });
}

if (cameraUrlInput) {
  try {
    const saved = localStorage.getItem(CAMERA_URL_STORAGE_KEY);
    cameraUrlInput.value = saved === 'http://192.168.1.10/stream'
      ? 'http://localhost:8081/video?view=raw'
      : saved || 'http://localhost:8081/video';
  } catch {
    cameraUrlInput.value = 'http://localhost:8081/video';
  }

  cameraUrlInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      if (!isCameraStreaming) {
        startCamera();
      }
    }
  });

  // Preset buttons handler
  const presetButtons = document.querySelectorAll('.btn-preset');
  function updatePresetHighlights(currentUrl) {
    presetButtons.forEach(btn => {
      btn.classList.toggle('active', btn.dataset.url === currentUrl);
    });
  }
  updatePresetHighlights(cameraUrlInput.value);

  cameraUrlInput.addEventListener('input', () => {
    updatePresetHighlights(cameraUrlInput.value.trim());
  });

  presetButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const url = btn.dataset.url;
      cameraUrlInput.value = url;
      updatePresetHighlights(url);
      if (isCameraStreaming) {
        stopCamera();
      }
      startCamera();
    });
  });
}

if (cameraStreamImg) {
  cameraStreamImg.addEventListener('load', () => {
    if (isCameraStreaming) {
      setCameraStatus('live', 'Đang phát');
    }
  });
  cameraStreamImg.addEventListener('error', () => {
    if (isCameraStreaming) {
      setCameraStatus('error', 'Lỗi tải luồng');
    }
  });
}

// Fullscreen controls
const cameraFullscreenBtn = document.querySelector('#camera-fullscreen-btn');
const cameraViewport = document.querySelector('#camera-viewport');

function toggleFullscreen() {
  if (!cameraViewport) return;
  if (!document.fullscreenElement) {
    if (cameraViewport.requestFullscreen) {
      cameraViewport.requestFullscreen();
    } else if (cameraViewport.webkitRequestFullscreen) {
      cameraViewport.webkitRequestFullscreen();
    }
  } else {
    if (document.exitFullscreen) {
      document.exitFullscreen();
    }
  }
}

if (cameraFullscreenBtn) {
  cameraFullscreenBtn.addEventListener('click', toggleFullscreen);
}
if (cameraViewport) {
  cameraViewport.addEventListener('dblclick', toggleFullscreen);
}

// Snapshot / Capture to Clipboard controls
const cameraSnapshotBtn = document.querySelector('#camera-snapshot-btn');
const cameraToast = document.querySelector('#camera-toast');

function showCameraToast(message, isSuccess = true) {
  if (!cameraToast) return;
  cameraToast.textContent = message;
  cameraToast.className = `camera-toast ${isSuccess ? 'success' : 'error'}`;
  clearTimeout(cameraToast._timer);
  cameraToast._timer = setTimeout(() => {
    cameraToast.classList.add('hidden');
  }, 2500);
}

async function captureSnapshotToClipboard() {
  if (!isCameraStreaming || !cameraStreamImg || cameraStreamImg.classList.contains('hidden')) {
    showCameraToast('⚠️ Hãy kết nối camera trước khi chụp ảnh', false);
    return;
  }

  try {
    const canvas = document.createElement('canvas');
    const width = cameraStreamImg.naturalWidth || cameraStreamImg.videoWidth || cameraStreamImg.clientWidth || 640;
    const height = cameraStreamImg.naturalHeight || cameraStreamImg.videoHeight || cameraStreamImg.clientHeight || 480;
    canvas.width = width;
    canvas.height = height;

    const ctx = canvas.getContext('2d');
    ctx.drawImage(cameraStreamImg, 0, 0, width, height);

    canvas.toBlob(async blob => {
      if (!blob) {
        showCameraToast('❌ Không thể tạo ảnh từ luồng camera', false);
        return;
      }

      try {
        if (navigator.clipboard && navigator.clipboard.write) {
          const item = new ClipboardItem({ 'image/png': blob });
          await navigator.clipboard.write([item]);

          if (cameraSnapshotBtn) {
            const originalText = cameraSnapshotBtn.innerHTML;
            cameraSnapshotBtn.innerHTML = '✓ Đã chép!';
            cameraSnapshotBtn.classList.add('success');
            setTimeout(() => {
              cameraSnapshotBtn.innerHTML = originalText;
              cameraSnapshotBtn.classList.remove('success');
            }, 2000);
          }

          showCameraToast('📋 Đã chép ảnh vào clipboard! (Nhấn Ctrl+V để dán)', true);
        } else {
          // Fallback download if clipboard API is not available
          const blobUrl = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = blobUrl;
          a.download = `posture_snapshot_${Date.now()}.png`;
          a.click();
          URL.revokeObjectURL(blobUrl);
          showCameraToast('💾 Trình duyệt không hỗ trợ clipboard, đã tải ảnh về máy!', true);
        }
      } catch (clipErr) {
        // Fallback: download image if clipboard write is blocked by permissions
        const blobUrl = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = blobUrl;
        a.download = `posture_snapshot_${Date.now()}.png`;
        a.click();
        URL.revokeObjectURL(blobUrl);
        showCameraToast('💾 Đã lưu ảnh vào mục Tải về (Download)', true);
      }
    }, 'image/png');
  } catch (err) {
    console.error('Snapshot capture error:', err);
    showCameraToast('❌ Không thể chụp ảnh (CORS giới hạn bởi camera)', false);
  }
}

if (cameraSnapshotBtn) {
  cameraSnapshotBtn.addEventListener('click', captureSnapshotToClipboard);
}
