const connection = document.querySelector('#connection');
const latestBox = document.querySelector('#seat-map');
const historyBox = document.querySelector('#history');
const form = document.querySelector('#filters');
const seatOptions = document.querySelector('#seat-options');
const pagePrevious = document.querySelector('#page-previous');
const pageNext = document.querySelector('#page-next');
const pageCaption = document.querySelector('#page-caption');
const freshnessStatus = document.querySelector('#freshness-status');
const PAGE_SIZE = 10;
const STALE_AFTER_SECONDS = 10;
const labelText = {upright: 'Thẳng', slouching: 'Cúi', leaning: 'Nghiêng', unknown: 'Chưa xác định'};
let activeFilters = {};
let inFlight = false;
let lastLatestSnapshot = '';
let lastHistorySnapshot = '';
let lastSeatOptionsSnapshot = '';
let historyItems = [];
let latestItems = [];
let visionStatus = {source_id: 'vision', ts: null, active_seat_ids: []};
let latestReceivedAt = null;
let historyReceivedAt = null;
let lastRenderedFreshness = '';
let latestLoadError = '';
let historyLoadError = '';
let visionStatusError = '';
let currentPage = 0;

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
  connection.lastElementChild.textContent = online ? 'API đã phản hồi' : 'Không nhận được phản hồi API';
  setText('#api-metric', online ? 'Online' : 'Offline');
  setText('#api-caption', online ? 'Đã nhận phản hồi HTTP' : 'Lỗi mạng hoặc hết thời gian chờ');
}

async function getJson(path) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(path, {cache: 'no-store', signal: controller.signal});
    if (!response.ok) {
      const error = new Error(`HTTP ${response.status}`);
      error.status = response.status;
      throw error;
    }
    try {
      return await response.json();
    } catch (error) {
      error.status = response.status;
      throw error;
    }
  } finally {
    clearTimeout(timeout);
  }
}

function updatePostureCounts(items, nowMs) {
  const freshItems = items.filter(item => isSeatFresh(item, nowMs));
  const counts = {upright: 0, slouching: 0, leaning: 0, unknown: 0};
  for (const item of freshItems) if (Object.hasOwn(counts, item.label)) counts[item.label] += 1;
  for (const [label, count] of Object.entries(counts)) {
    setText(`#count-${label}`, count);
    const meter = document.querySelector(`#count-${label}`).parentElement.querySelector('[role="meter"]');
    meter.setAttribute('aria-valuemax', Math.max(1, freshItems.length));
    meter.setAttribute('aria-valuenow', count);
    document.querySelector(`#bar-${label}`).style.width = freshItems.length ? `${count / freshItems.length * 100}%` : '0%';
  }
  setText('#seat-count', `${freshItems.length} / ${items.length}`);
}

function heartbeatFresh(nowMs) {
  return DashboardUtils.eventFreshness(visionStatus.ts, nowMs, STALE_AFTER_SECONDS).state === 'fresh';
}

function isSeatFresh(event, nowMs) {
  return DashboardUtils.heartbeatFreshness(
    visionStatus.ts, nowMs, visionStatus.active_seat_ids, event.seat_id, STALE_AFTER_SECONDS,
  ).fresh;
}

function renderSeats(items, nowMs) {
  latestBox.replaceChildren();
  if (!items.length) {
    const empty = document.createElement('div'); empty.className = 'empty-state';
    const icon = document.createElement('span'); icon.className = 'empty-icon'; icon.textContent = '⌁';
    const title = document.createElement('strong'); title.textContent = 'Chưa có sự kiện';
    const message = document.createElement('p'); message.textContent = 'Dashboard không phân biệt được phòng trống với pipeline dừng.';
    empty.append(icon, title, message); latestBox.append(empty);
    return;
  }
  for (const event of items) {
    const freshness = {state: isSeatFresh(event, nowMs) ? 'fresh' : 'stale'};
    const card = document.createElement('article');
    card.className = `seat-card posture-${event.label}${freshness.state === 'fresh' ? '' : ' seat-stale'}`;
    const icon = document.createElement('span'); icon.className = 'seat-icon'; icon.textContent = 'S';
    const details = document.createElement('div'); details.className = 'seat-details';
    const name = document.createElement('strong'); name.textContent = event.seat_id;
    const state = document.createElement('span'); state.className = 'seat-state'; state.textContent = labelText[event.label] || event.label;
    details.append(name, state);
    const angle = document.createElement('span'); angle.className = 'seat-angle';
    angle.textContent = DashboardUtils.formatAngle(event.trunk_angle);
    card.append(icon, details, angle);
    const time = document.createElement('span'); time.className = 'seat-time';
    const freshnessLabel = freshness.state === 'stale' ? 'Không được quan sát gần đây' : 'Được quan sát gần đây';
    time.textContent = `${freshnessLabel} · Log tư thế ${formatTime(event.ts)}`;
    const date = new Date(event.ts);
    if (!Number.isNaN(date.getTime())) time.title = `${date.toISOString()} UTC`;
    card.append(time);
    latestBox.append(card);
  }
}

function filteredHistoryItems() {
  return DashboardUtils.filterEventsByLabel(historyItems, activeFilters.label || '');
}

function renderEvents() {
  historyBox.replaceChildren();
  const visibleItems = filteredHistoryItems();
  const pageCount = Math.max(1, Math.ceil(visibleItems.length / PAGE_SIZE));
  currentPage = Math.min(currentPage, pageCount - 1);
  const start = currentPage * PAGE_SIZE;
  const pageItems = visibleItems.slice(start, start + PAGE_SIZE);
  if (!pageItems.length) {
    historyBox.innerHTML = '<div class="empty-inline">Không có sự kiện phù hợp với bộ lọc.</div>';
  } else {
    for (const event of pageItems) {
      const row = document.createElement('article');
      row.className = `event-row posture-${event.label}`;
      const marker = document.createElement('span'); marker.className = 'event-marker';
      marker.textContent = event.label === 'upright' ? '✓' : event.label === 'slouching' ? '⌁' : event.label === 'leaning' ? '◒' : '?';
      const body = document.createElement('div'); body.className = 'event-body';
      const top = document.createElement('div'); top.className = 'event-topline';
      const label = document.createElement('strong'); label.textContent = labelText[event.label] || event.label;
      const seat = document.createElement('span'); seat.className = 'event-seat'; seat.textContent = event.seat_id;
      const timestamp = document.createElement('time'); timestamp.textContent = formatTime(event.ts);
      const date = new Date(event.ts);
      if (!Number.isNaN(date.getTime())) timestamp.title = `${date.toISOString()} UTC`;
      top.append(label, seat, timestamp);
      const meta = document.createElement('div'); meta.className = 'event-meta';
      const angle = event.trunk_angle == null ? 'Chưa có góc thân' : `Góc thân ${event.trunk_angle}°`;
      const occupant = event.occupant_id ? ` · Mã theo dõi ${event.occupant_id}` : ' · Không có mã theo dõi';
      meta.textContent = `${angle} · Tin cậy ${Math.round(Number(event.confidence) * 100)}%${occupant}`;
      const track = document.createElement('div'); track.className = 'confidence-track';
      const fill = document.createElement('span');
      fill.style.width = `${Math.max(0, Math.min(100, Number(event.confidence) * 100))}%`;
      track.append(fill);
      body.append(top, meta, track); row.append(marker, body); historyBox.append(row);
    }
  }
  pagePrevious.disabled = currentPage === 0;
  pageNext.disabled = currentPage >= pageCount - 1;
  pageCaption.textContent = `Trang ${currentPage + 1} / ${pageCount}`;
}

function updateHistoryCaption() {
  const visibleItems = filteredHistoryItems();
  const start = currentPage * PAGE_SIZE;
  const visibleCount = Math.min(PAGE_SIZE, Math.max(0, visibleItems.length - start));
  setText('#history-caption', `Hiển thị ${visibleCount} / ${visibleItems.length} sự kiện gần đây đã tải`);
  setText('#event-count', visibleItems.length);
}

function updateFreshness(nowMs) {
  const sourceFresh = heartbeatFresh(nowMs);
  const status = sourceFresh
    ? `Vision đang gửi heartbeat; quan sát thấy ${visionStatus.active_seat_ids.length} seat trong ${STALE_AFTER_SECONDS} giây gần đây. Đây là trạng thái quan sát, không phải xác nhận danh tính.`
    : `Không nhận heartbeat Vision trong ${STALE_AFTER_SECONDS} giây; trạng thái quan sát đã stale.`;
  const apiIssue = latestLoadError ? ` Không tải được dữ liệu vị trí: ${latestLoadError}.` : '';
  const historyIssue = historyLoadError ? ` Không tải được lịch sử: ${historyLoadError}.` : '';
  const visionIssue = visionStatusError ? ` Không tải được heartbeat: ${visionStatusError}.` : '';
  const nextText = `${status}${apiIssue}${historyIssue}${visionIssue}`;
  if (freshnessStatus.textContent !== nextText) freshnessStatus.textContent = nextText;
  const renderSignature = JSON.stringify(latestItems.map(item => [
    item, isSeatFresh(item, nowMs),
  ]));
  if (renderSignature !== lastRenderedFreshness) {
    renderSeats(latestItems, nowMs);
    lastRenderedFreshness = renderSignature;
  }
  updatePostureCounts(latestItems, nowMs);
}

async function refresh() {
  if (inFlight || document.hidden) return;
  inFlight = true;
  try {
    const query = new URLSearchParams();
    if (activeFilters.seat_id) query.set('seat_id', activeFilters.seat_id);
    if (activeFilters.from) query.set('from', DashboardUtils.utcParam(activeFilters.from));
    if (activeFilters.to) query.set('to', DashboardUtils.utcParam(activeFilters.to));
    query.set('limit', '100');
    const responses = await Promise.allSettled([
      getJson('/api/events/latest'),
      getJson(`/api/events?${query}`),
      getJson('/api/status/vision'),
    ]);
    const [latestResponse, historyResponse, visionResponse] = responses;
    const apiResponded = DashboardUtils.hasAvailableEndpoint(responses);
    updateConnection(apiResponded);
    const receivedAt = new Date();
    const previousLatestSnapshot = JSON.stringify(latestItems);
    const latestResult = DashboardUtils.applyEndpointResponse(
      {data: latestItems, receivedAt: latestReceivedAt}, latestResponse, receivedAt,
    );
    latestItems = latestResult.data;
    latestReceivedAt = latestResult.receivedAt;
    latestLoadError = latestResult.error;
    if (visionResponse.status === 'fulfilled' && visionResponse.value &&
        Array.isArray(visionResponse.value.active_seat_ids)) {
      visionStatus = visionResponse.value;
      visionStatusError = '';
    } else if (visionResponse.status === 'rejected') {
      visionStatusError = visionResponse.reason?.status
        ? `HTTP ${visionResponse.reason.status}` : 'lỗi mạng';
    } else {
      visionStatusError = 'payload không hợp lệ';
    }
    if (latestResponse.status === 'fulfilled') {
      const latestSnapshot = JSON.stringify(latestItems);
      if (latestSnapshot !== lastLatestSnapshot) lastLatestSnapshot = latestSnapshot;
      if (latestSnapshot !== previousLatestSnapshot) lastRenderedFreshness = '';
      setText('#seat-snapshot-caption', `Snapshot nhận lúc ${formatTime(latestReceivedAt)}`);
      const seatIds = [...new Set(latestItems.map(event => event.seat_id))].sort(DashboardUtils.compareSeatIds);
      const seatOptionsSnapshot = JSON.stringify(seatIds);
      if (seatOptionsSnapshot !== lastSeatOptionsSnapshot) {
        seatOptions.replaceChildren();
        for (const seatId of seatIds) {
          const option = document.createElement('option'); option.value = seatId; seatOptions.append(option);
        }
        lastSeatOptionsSnapshot = seatOptionsSnapshot;
      }
    }
    const historyResult = DashboardUtils.applyEndpointResponse(
      {data: historyItems, receivedAt: historyReceivedAt}, historyResponse, receivedAt,
    );
    const previousHistoryLoadError = historyLoadError;
    historyItems = historyResult.data;
    historyReceivedAt = historyResult.receivedAt;
    historyLoadError = historyResult.error;
    if (historyResponse.status === 'fulfilled') {
      const history = historyItems;
      const historySnapshot = JSON.stringify(history);
      if (historySnapshot !== lastHistorySnapshot) {
        historyItems = history;
        renderEvents();
        updateHistoryCaption();
        lastHistorySnapshot = historySnapshot;
      } else if (previousHistoryLoadError) {
        updateHistoryCaption();
      }
      setText('#event-count', filteredHistoryItems().length);
    } else {
      const snapshotTime = historyReceivedAt ? formatTime(historyReceivedAt) : 'chưa có snapshot';
      setText('#history-caption', `${historyLoadError}; đang giữ snapshot lịch sử nhận lúc ${snapshotTime}`);
    }
    updateFreshness(Date.now());
  } catch (error) {
    if (error instanceof RangeError) setText('#history-caption', 'Thời gian bộ lọc không hợp lệ.');
    else { updateConnection(Boolean(error.status)); console.error(error); }
  } finally {
    inFlight = false;
  }
}

pagePrevious.addEventListener('click', () => {
  if (currentPage > 0) { currentPage -= 1; renderEvents(); updateHistoryCaption(); }
});
pageNext.addEventListener('click', () => {
  if ((currentPage + 1) * PAGE_SIZE < filteredHistoryItems().length) { currentPage += 1; renderEvents(); updateHistoryCaption(); }
});

form.addEventListener('submit', event => {
  event.preventDefault();
  const data = new FormData(form);
  const nextFilters = {
    seat_id: data.get('seat_id').trim(),
    label: (data.get('label') || '').trim(),
    from: data.get('from'),
    to: data.get('to'),
  };
  try {
    if (nextFilters.from && nextFilters.to && DashboardUtils.utcParam(nextFilters.from) >= DashboardUtils.utcParam(nextFilters.to)) {
      setText('#history-caption', 'Khoảng thời gian không hợp lệ: “Từ” phải trước “Đến”.'); return;
    }
  } catch {
    setText('#history-caption', 'Thời gian bộ lọc không hợp lệ.'); return;
  }
  activeFilters = nextFilters;
  currentPage = 0;
  lastHistorySnapshot = '';
  refresh();
});

form.addEventListener('reset', () => {
  activeFilters = {};
  currentPage = 0;
  lastHistorySnapshot = '';
  setTimeout(refresh, 0);
});

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});

refresh();
setInterval(refresh, 2000);
setInterval(() => updateFreshness(Date.now()), 1000);

// ==========================================
// Live Camera Stream Integration
// ==========================================
const CAMERA_URL_STORAGE_KEY = 'classroom_posture_cam_url';
const cameraForm = document.querySelector('#camera-form');
const cameraUrlInput = document.querySelector('#camera-url');
const cameraStartBtn = document.querySelector('#camera-start');
const cameraStopBtn = document.querySelector('#camera-stop');
const cameraStreamImg = document.querySelector('#camera-preview');
const cameraPlaceholder = document.querySelector('#camera-placeholder');
const cameraStatus = document.querySelector('#camera-status');
const cameraStatusText = document.querySelector('#camera-status-text');
const cameraHelp = document.querySelector('#camera-help');
const cameraFpsBadge = document.querySelector('#camera-fps-badge');
const fpsVal = document.querySelector('#fps-val');

let isCameraStreaming = false;
let cameraHealthInterval = null;
let fpsPollInterval = null;
let cameraConnectTimer = null;
let cameraReconnectTimer = null;

function setCameraStatus(state, message) {
  if (cameraStatus && cameraStatusText) {
    cameraStatus.className = `camera-status ${state}`;
    cameraStatusText.textContent = message;
  }
}

function parseHttpStreamUrl(raw) {
  const parsed = new URL((raw || '').trim());
  if (parsed.protocol !== 'http:' || !parsed.hostname || parsed.username || parsed.password) {
    throw new Error('unsupported URL');
  }
  return parsed;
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
    const resp = await fetch(statusUrl, {signal: controller.signal});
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
    clearTimeout(cameraConnectTimer);
    setCameraStatus('live', 'Đang phát');
    if (cameraStartBtn) cameraStartBtn.disabled = false;
  }
}

function stopCamera(message = 'Đã tắt') {
  clearTimeout(cameraConnectTimer);
  clearTimeout(cameraReconnectTimer);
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
  isCameraStreaming = false;
  if (cameraStreamImg) {
    cameraStreamImg.removeAttribute('src');
    cameraStreamImg.classList.add('hidden');
  }
  if (cameraPlaceholder) cameraPlaceholder.classList.remove('hidden');
  setCameraStatus('stopped', message);
  if (cameraStartBtn) cameraStartBtn.disabled = false;
  if (cameraStopBtn) cameraStopBtn.disabled = true;
}

async function sendVisionControl(action) {
  const response = await fetch('/api/vision/control', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action}),
  });
  let result = {};
  try {
    result = await response.json();
  } catch {
    // The proxy may return a plain HTTP error when unavailable.
  }
  if (!response.ok) {
    throw new Error(result.error || `Không gửi được lệnh (${response.status})`);
  }
  return result;
}

async function startCamera() {
  if (!cameraUrlInput || !cameraStreamImg) return;
  let streamUrl;
  try {
    streamUrl = parseHttpStreamUrl(cameraUrlInput.value);
  } catch {
    stopCamera('URL không hợp lệ');
    if (cameraHelp) {
      cameraHelp.textContent = 'Nhập URL HTTP hợp lệ, ví dụ http://localhost:8081/video hoặc http://192.168.1.105/stream. Không dùng HTTPS hoặc thông tin đăng nhập trong URL.';
    }
    cameraUrlInput.setAttribute('aria-invalid', 'true');
    cameraUrlInput.focus();
    return;
  }
  cameraUrlInput.removeAttribute('aria-invalid');
  const url = streamUrl.href;
  try {
    localStorage.setItem(CAMERA_URL_STORAGE_KEY, url);
  } catch {
    // Ignore storage quota/permission errors
  }

  stopCamera('Đang kết nối…');
  setCameraStatus('connecting', 'Đang kết nối…');
  if (cameraHelp) {
    cameraHelp.textContent = 'Đang yêu cầu Vision khởi động pipeline trước khi kết nối luồng hình.';
  }
  if (cameraStartBtn) cameraStartBtn.disabled = true;
  if (cameraStopBtn) cameraStopBtn.disabled = true;

  try {
    await sendVisionControl('start');
  } catch (error) {
    stopCamera('Không khởi động được Vision');
    if (cameraHelp) cameraHelp.textContent = `${error.message}. Kiểm tra API, broker và cấu hình điều khiển Vision.`;
    return;
  }

  if (cameraStopBtn) cameraStopBtn.disabled = false;
  if (cameraHelp) {
    cameraHelp.textContent = 'Đang kết nối luồng hình. Nút Dừng sẽ ngắt luồng, capture và xử lý Vision; ESP32-CAM có thể vẫn bật nguồn.';
  }
  if (cameraPlaceholder) cameraPlaceholder.classList.add('hidden');
  cameraStreamImg.classList.remove('hidden');
  if (cameraFpsBadge) {
    cameraFpsBadge.classList.remove('hidden');
    if (fpsVal) fpsVal.textContent = '—';
  }

  if (streamUrl.hostname === 'localhost' || streamUrl.hostname === '127.0.0.1') {
    cameraStreamImg.crossOrigin = 'anonymous';
  } else {
    cameraStreamImg.removeAttribute('crossorigin');
  }
  isCameraStreaming = true;
  cameraStreamImg.src = url;

  cameraConnectTimer = setTimeout(() => {
    if (isCameraStreaming && cameraStatus && cameraStatus.classList.contains('connecting')) {
      stopCamera('Hết thời gian chờ');
      if (cameraHelp) {
        cameraHelp.textContent = 'Chưa nhận được hình ảnh. Kiểm tra camera, URL luồng, mạng LAN và thử lại.';
      }
    }
  }, 10000);

  cameraHealthInterval = setInterval(checkCameraFrame, 500);
  fpsPollInterval = setInterval(pollFps, 1000);
  pollFps();
}

if (cameraForm) {
  cameraForm.addEventListener('submit', event => {
    event.preventDefault();
    startCamera();
  });
}

if (cameraStopBtn) {
  cameraStopBtn.addEventListener('click', async () => {
    cameraStopBtn.disabled = true;
    setCameraStatus('connecting', 'Đang dừng Vision…');
    try {
      await sendVisionControl('stop');
      stopCamera('Đã gửi lệnh dừng Vision');
      if (cameraHelp) cameraHelp.textContent = 'Đã gửi lệnh dừng lên broker. API chưa xác nhận Vision đã áp dụng; ESP32-CAM có thể vẫn bật nguồn.';
    } catch (error) {
      cameraStopBtn.disabled = false;
      setCameraStatus('live', 'Chưa xác nhận dừng');
      if (cameraHelp) cameraHelp.textContent = `${error.message}. Luồng Vision có thể vẫn đang chạy.`;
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

  const presetButtons = document.querySelectorAll('.btn-preset');
  function updatePresetHighlights(currentUrl) {
    presetButtons.forEach(btn => {
      btn.classList.toggle('active', btn.dataset.url === currentUrl);
    });
  }
  updatePresetHighlights(cameraUrlInput.value);

  cameraUrlInput.addEventListener('input', () => {
    cameraUrlInput.removeAttribute('aria-invalid');
    updatePresetHighlights(cameraUrlInput.value.trim());
  });

  presetButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const url = btn.dataset.url;
      cameraUrlInput.value = url;
      updatePresetHighlights(url);
      startCamera();
    });
  });
}

if (cameraStreamImg) {
  cameraStreamImg.addEventListener('load', () => {
    if (!isCameraStreaming || !cameraStreamImg.hasAttribute('src')) return;
    clearTimeout(cameraConnectTimer);
    setCameraStatus('live', 'Đang phát');
    if (cameraStartBtn) cameraStartBtn.disabled = false;
    if (cameraHelp) {
      cameraHelp.textContent = 'Luồng đang hiển thị trực tiếp trong trình duyệt; frame không được lưu. Dừng camera sẽ gửi lệnh dừng capture và xử lý Vision, không tắt nguồn ESP32-CAM.';
    }
  });
  cameraStreamImg.addEventListener('error', () => {
    if (!isCameraStreaming || !cameraStreamImg.hasAttribute('src')) return;
    setCameraStatus('connecting', 'Mất kết nối, đang thử lại…');
    clearTimeout(cameraReconnectTimer);
    cameraReconnectTimer = setTimeout(reconnectCameraStream, 3000);
  });
}

window.addEventListener('pagehide', () => stopCamera());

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
  } else if (document.exitFullscreen) {
    document.exitFullscreen();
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
          const item = new ClipboardItem({'image/png': blob});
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
          const blobUrl = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = blobUrl;
          a.download = `posture_snapshot_${Date.now()}.png`;
          a.click();
          URL.revokeObjectURL(blobUrl);
          showCameraToast('💾 Trình duyệt không hỗ trợ clipboard, đã tải ảnh về máy!', true);
        }
      } catch {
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
