const dropzone = document.querySelector('#dropzone');
const fileInput = document.querySelector('#file-input');
const pickButton = document.querySelector('#pick-button');
const statusText = document.querySelector('#status');
const resultSection = document.querySelector('#result-section');
const resultImage = document.querySelector('#result-image');
const download = document.querySelector('#download');
const summary = document.querySelector('#summary');
const saveButton = document.querySelector('#save-button');
const saveStatus = document.querySelector('#save-status');
let currentFile = null;
let currentData = null;
const postureLabels = {upright: 'Thẳng', slouching: 'Cúi/gù', leaning: 'Nghiêng', unknown: 'Chưa xác định'};

function setStatus(message, kind = '') {
  statusText.textContent = message;
  statusText.className = `status ${kind}`;
}

function renderSummary(data) {
  summary.replaceChildren();
  const title = document.createElement('h3');
  title.textContent = `${data.count} người được phát hiện`;
  summary.append(title);
  if (!data.detections.length) {
    const empty = document.createElement('p');
    empty.textContent = 'Không tìm thấy pose đủ confidence trong ảnh.';
    summary.append(empty);
    return;
  }
  for (const [index, item] of data.detections.entries()) {
    const card = document.createElement('article');
    card.className = 'detection';
    const label = postureLabels[item.label] ?? postureLabels.unknown;
    card.innerHTML = `<strong>Người ${index + 1} · Luật hình học: ${label}</strong><span>Góc: ${item.angle == null ? '—' : `${item.angle}°`} · Confidence: ${(Number(item.confidence) * 100).toFixed(1)}%</span>`;
    if (item.learned_label != null) {
      const prediction = document.createElement('strong');
      prediction.textContent = `Model đã train: ${postureLabels[item.learned_label] ?? postureLabels.unknown}`;
      card.append(prediction);
    }
    const backCheck = document.createElement(item.backward_recline ? 'strong' : 'span');
    if (item.backward_recline) {
      backCheck.textContent = `Không đạt tiêu chí ngồi thẳng · Ngả sau ${item.backward_angle}°`;
    } else if (item.backward_angle == null) {
      backCheck.textContent = 'Ngả sau: chưa đánh giá được từ góc nhìn hoặc keypoint này.';
    } else {
      backCheck.textContent = 'Ngả sau: dưới ngưỡng cảnh báo.';
    }
    card.append(backCheck);
    const select = document.createElement('select');
    select.className = 'ground-truth';
    for (const [value, text] of [['upright', 'Nhãn đúng: Thẳng'], ['slouching', 'Nhãn đúng: Cúi/gù'], ['leaning', 'Nhãn đúng: Nghiêng'], ['unknown', 'Nhãn đúng: Chưa xác định']]) {
      const option = document.createElement('option'); option.value = value; option.textContent = text;
      if (value === item.label) option.selected = true;
      select.append(option);
    }
    card.append(select);
    const keypointBox = document.createElement('div'); keypointBox.className = 'keypoint-box';
    for (const [name, point] of Object.entries(item.keypoints || {})) {
      if (point == null) continue;
      const confidence = Number((item.keypoint_confidences || {})[name] || 0);
      const row = document.createElement('label'); row.className = 'keypoint-row';
      const text = document.createElement('span'); text.textContent = `${name} (${Number(point[0]).toFixed(0)}, ${Number(point[1]).toFixed(0)}) · ${(confidence * 100).toFixed(0)}%`;
      const input = document.createElement('input'); input.placeholder = 'Nhận xét keypoint'; input.dataset.keypoint = name;
      row.append(text, input); keypointBox.append(row);
    }
    card.append(keypointBox);
    summary.append(card);
  }
}

async function evaluate(file) {
  if (!file || !file.type.startsWith('image/')) {
    setStatus('Hãy chọn hoặc dán một file ảnh JPEG, PNG hoặc WebP.', 'error');
    return;
  }
  if (file.size > 10 * 1024 * 1024) {
    setStatus('Ảnh vượt quá giới hạn 10 MB.', 'error');
    return;
  }
  setStatus('Đang chạy mô hình…', 'busy');
  currentFile = file;
  const form = new FormData();
  form.append('image', file, file.name || 'pasted-image.png');
  try {
    const response = await fetch('/api/evaluate', {method: 'POST', body: form});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Không thể đánh giá ảnh');
    resultImage.src = data.image;
    currentData = data;
    download.href = data.image;
    renderSummary(data);
    resultSection.classList.remove('hidden');
    setStatus('Đã đánh giá xong.', 'ok');
  } catch (error) {
    setStatus(error.message, 'error');
  }
}

async function fileToDataUrl(file) {
  return await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

async function saveReviewedSample() {
  if (!currentFile || !currentData) return;
  saveButton.disabled = true;
  saveStatus.textContent = 'Đang lưu…';
  try {
    const persons = [...document.querySelectorAll('.detection')].map((card, index) => {
      const item = currentData.detections[index];
      const comments = {};
      card.querySelectorAll('[data-keypoint]').forEach(input => {
        if (input.value.trim()) comments[input.dataset.keypoint] = input.value.trim();
      });
      return {...item, prediction_label: item.label, ground_truth_label: card.querySelector('.ground-truth').value, comments};
    });
    const response = await fetch('/api/samples', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        filename: currentFile.name || 'pasted-image.jpg',
        original_image: await fileToDataUrl(currentFile),
        annotated_image: currentData.image,
        persons,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Không thể lưu sample');
    saveStatus.textContent = `Đã lưu local: ${data.sample_id}`;
  } catch (error) {
    saveStatus.textContent = error.message;
  } finally {
    saveButton.disabled = false;
  }
}

saveButton.addEventListener('click', saveReviewedSample);

pickButton.addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', () => evaluate(fileInput.files[0]));
dropzone.addEventListener('dragover', event => { event.preventDefault(); dropzone.classList.add('dragging'); });
dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragging'));
dropzone.addEventListener('drop', event => { event.preventDefault(); dropzone.classList.remove('dragging'); evaluate(event.dataTransfer.files[0]); });
document.addEventListener('paste', event => {
  const image = [...event.clipboardData.items].find(item => item.type.startsWith('image/'));
  if (image) evaluate(image.getAsFile());
});
