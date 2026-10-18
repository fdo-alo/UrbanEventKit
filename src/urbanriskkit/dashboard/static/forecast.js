const forecastControls = document.querySelector('#forecast-controls');
if (forecastControls) {
  const city = forecastControls.dataset.city;
  const status = document.querySelector('#forecast-job-status');
  const buttons = [...forecastControls.querySelectorAll('[data-forecast-job]')];
  async function jsonRequest(url, options = {}) {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Request failed');
    return data;
  }
  for (const button of buttons) button.addEventListener('click', async () => {
    const previous = buttons.map(b => b.disabled);
    buttons.forEach(b => { b.disabled = true; });
    try {
      const payload = {city, steps: [button.dataset.forecastJob]};
      if (button.dataset.forecastJob === 'forecast_validation') {
        payload.forecast_validation_options = {
          forecast_validation_run_id: document.querySelector('#forecast-validation-run').value,
          forecast_observed_through: document.querySelector('#forecast-observed-through').value
        };
      }
      const job = await jsonRequest('/api/jobs', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
      });
      let current = job;
      while (!['completed', 'failed', 'cancelled'].includes(current.status)) {
        status.textContent = `${current.status}: ${current.current_step || ''} ${current.progress}%`;
        await new Promise(resolve => setTimeout(resolve, 1500));
        current = await jsonRequest(`/api/jobs/${encodeURIComponent(job.id)}`);
      }
      if (current.status !== 'completed') throw new Error(current.error || current.status);
      window.location.reload();
    } catch (error) {
      status.textContent = error.message;
      buttons.forEach((b, i) => { b.disabled = previous[i]; });
    }
  });
  const monitorStatus = document.querySelector('#forecast-monitor-status');
  async function monitorRequest(method) {
    try {
      const data = await jsonRequest(`/api/cities/${encodeURIComponent(city)}/forecast/monitor`, {
        method, headers: {'Content-Type': 'application/json'},
        ...(method === 'POST' ? {body: JSON.stringify({poll_seconds: Number(document.querySelector('#forecast-poll-seconds').value)})} : {})
      });
      monitorStatus.textContent = `${data.running ? 'Running' : 'Stopped'}${data.error ? ': ' + data.error : ''}${data.last_job ? ' · Latest job: ' + data.last_job : ''}`;
    } catch (error) { monitorStatus.textContent = error.message; }
  }
  document.querySelector('#forecast-monitor-start').addEventListener('click', () => monitorRequest('POST'));
  document.querySelector('#forecast-monitor-stop').addEventListener('click', () => monitorRequest('DELETE'));
  setInterval(() => monitorRequest('GET'), 10000);
}
