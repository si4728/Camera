"""Bottom-of-console camera enabled controls."""
import html


def panel(cameras, available):
    rows = []
    for camera in cameras:
        value = str(camera.enabled).lower()
        buttons = ''.join(
            f'<button type="button" class="camera-enabled-option{" selected" if camera.enabled == enabled else ""}" '
            f'data-enabled="{str(enabled).lower()}" aria-pressed="{str(camera.enabled == enabled).lower()}" '
            f'aria-label="{html.escape(camera.name)} enabled {str(enabled).lower()}"'
            f'{" disabled" if not available or camera.enabled == enabled else ""}>'
            f'{"TRUE · 사용" if enabled else "FALSE · 미사용"}</button>'
            for enabled in (True, False)
        )
        rows.append(f'<li class="camera-enabled-row" data-camera-id="{html.escape(camera.id)}" data-enabled="{value}">'
            f'<div><strong>{html.escape(camera.name)}</strong><span>{html.escape(camera.id)}</span></div>'
            f'<span class="camera-enabled-value">enabled = {value}</span><div class="camera-enabled-options">{buttons}</div></li>')
    note = '변경 즉시 적용하고 config에 저장합니다. 미사용 카메라는 영상 화면에서 숨깁니다.' if available else '실시간 변경은 config 기반 영상 서버에서 사용할 수 있습니다.'
    return '<section class="camera-toggle-console training-panel" aria-label="카메라 사용 설정">' \
        '<header><div><p>CAMERA ENABLED</p><h2>카메라 사용 설정</h2></div></header>' \
        f'<p class="training-help">{note}</p><ul class="camera-enabled-list">{"".join(rows)}</ul>' \
        '<p class="camera-toggle-message" role="status" aria-live="polite"></p></section>'


CSS = """
.camera-enabled-list{list-style:none;padding:0;margin:16px 0 0;display:grid;gap:9px}
.camera-enabled-row{display:flex;align-items:center;gap:16px;flex-wrap:wrap;background:#101f32;border:1px solid #28415f;border-radius:10px;padding:12px}
.camera-enabled-row>div:first-child{flex:1;min-width:150px;display:grid;gap:4px}
.camera-enabled-row>div:first-child span{font-size:12px;color:#91a4bb}
.camera-enabled-value{font-size:12px;color:#91a4bb}.camera-enabled-row[data-enabled="true"] .camera-enabled-value{color:#86efac}
.camera-enabled-options{display:flex;gap:7px}.camera-enabled-option{border:1px solid #385574;border-radius:8px;background:#13263c;color:#dce9f7;padding:9px 13px;cursor:pointer}
.camera-enabled-option.selected[data-enabled="true"]{border-color:#34d399;background:#064e3b;color:#bbf7d0}
.camera-enabled-option.selected[data-enabled="false"]{border-color:#94a3b8;background:#334155;color:#e2e8f0}
.camera-enabled-option:disabled:not(.selected){opacity:.45;cursor:wait}.camera-enabled-option.selected{cursor:default}
.camera-toggle-message{font-size:13px;color:#93c5fd;min-height:1.2em}.camera-toggle-message.error{color:#fda4af}
.camera-empty{padding:30px;color:#91a4bb;text-align:center}
"""

JS = """
(() => {
  const panel=document.querySelector('.camera-toggle-console');if(!panel)return;
  const message=panel.querySelector('.camera-toggle-message');let busy=false;
  panel.addEventListener('click',async event=>{
    const button=event.target.closest('.camera-enabled-option');if(!button||button.disabled||busy)return;
    const row=button.closest('.camera-enabled-row'),enabled=button.dataset.enabled==='true';
    busy=true;panel.setAttribute('aria-busy','true');panel.querySelectorAll('button').forEach(b=>b.disabled=true);
    message.classList.remove('error');message.textContent=`${row.dataset.cameraId} ${enabled?'활성화':'비활성화'} 중…`;
    try{
      const response=await fetch(`/api/v1/cameras/${encodeURIComponent(row.dataset.cameraId)}/enabled`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled})});
      const result=await response.json();if(!response.ok)throw new Error(result.error||'카메라 상태 변경 실패');
      // Render the authoritative enabled camera list; existing streams keep running.
      window.location.reload();
    }catch(error){
      message.classList.add('error');message.textContent=error.message;
      panel.querySelectorAll('.camera-enabled-row').forEach(r=>r.querySelectorAll('button').forEach(b=>b.disabled=b.dataset.enabled===r.dataset.enabled));
      panel.removeAttribute('aria-busy');busy=false;
    }
  });
})();
"""
