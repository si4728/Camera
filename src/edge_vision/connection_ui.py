"""Connection diagnostics controls; actions run only after an explicit click."""
PANEL_HTML = """
<section class="connection-panel training-panel" aria-label="ONVIF 카메라 탐색">
<header><div><p>CAMERA CONNECTION</p><h2>ONVIF 카메라 탐색</h2></div></header>
<p>카메라가 연결된 인터페이스의 IPv4 주소를 선택하세요. 장치 응답에서 ONVIF 서비스 주소를 확인합니다.</p>
<label>인터페이스 IPv4 <input class="onvif-interface" value="0.0.0.0" aria-label="ONVIF 인터페이스 IPv4"></label>
<button class="onvif-discover" type="button">ONVIF 장치 탐색</button>
<p class="onvif-state" role="status">대기</p><ul class="onvif-devices"></ul>
<p>장치 등록·인증 설정은 camera_connect register 명령으로 검증 후 저장합니다. 다른 VLAN·VPN 장치는 서비스 주소로 직접 등록할 수 있습니다.</p>
</section>
"""

JS = """
(() => {
  const labels={authentication_failed:'인증정보 확인 필요',credential_environment_missing:'인증 환경변수 없음',frame_timeout:'영상 프레임 수신 시간 초과',cleanup_incomplete:'이전 연결 종료 대기',onvif_source_selection_required:'NVR 영상 채널 선택 필요',unsupported_http_media:'지원 영상 형식이 아님',connection_failed:'연결 실패',invalid_frame:'영상 디코딩 검증 실패',tls_error:'인증서 또는 TLS 연결 확인 필요'};
  for(const card of document.querySelectorAll('.camera-card')){
    const button=card.querySelector('.connection-probe'),output=card.querySelector('.connection-result');
    if(!button)continue;
    const endpoint=`/api/v1/cameras/${encodeURIComponent(card.dataset.cameraId)}/connection`;
    const render=data=>{
      button.disabled=!!data.running;
      if(data.running){output.textContent='실제 영상 연결을 확인하고 있습니다…';return;}
      if(data.success){const c=data.connection||{};output.textContent=`연결 확인: ${c.selected_url||''} · ${c.transport||''} · ${data.frames}프레임 (단기 시험)`;}
      else if(data.error)output.textContent=labels[data.error]||`연결 확인 실패: ${data.error}`;
    };
    const poll=async()=>{try{const response=await fetch(endpoint,{cache:'no-store'});if(!response.ok)throw new Error('조회 실패');const data=await response.json();render(data);if(data.running)setTimeout(poll,1000);}catch(error){output.textContent=error.message;button.disabled=false;}};
    button.addEventListener('click',async()=>{button.disabled=true;output.textContent='연결 시험 요청 중';try{const response=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});const data=await response.json();if(!response.ok)throw new Error(data.error||'요청 실패');render(data);setTimeout(poll,300);}catch(error){output.textContent=error.message;button.disabled=false;}});
  }
  const panel=document.querySelector('.connection-panel');if(!panel)return;
  const button=panel.querySelector('.onvif-discover'),state=panel.querySelector('.onvif-state'),list=panel.querySelector('.onvif-devices');
  const render=data=>{button.disabled=!!data.running;state.textContent=data.running?'ONVIF 응답 확인 중':data.error?(labels[data.error]||data.error):data.state==='completed'?`${(data.devices||[]).length}개 장치 확인`:'대기';list.replaceChildren();for(const device of data.devices||[]){const item=document.createElement('li');item.textContent=device.device_url;list.append(item);}};
  const poll=async()=>{try{const response=await fetch('/api/v1/onvif/discovery',{cache:'no-store'});if(!response.ok)throw new Error('조회 실패');const data=await response.json();render(data);if(data.running)setTimeout(poll,500);}catch(error){state.textContent=error.message;button.disabled=false;}};
  button.addEventListener('click',async()=>{button.disabled=true;try{const response=await fetch('/api/v1/onvif/discovery',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({interface:panel.querySelector('.onvif-interface').value.trim()})});const data=await response.json();if(!response.ok)throw new Error(data.error||'탐색 실패');render(data);setTimeout(poll,300);}catch(error){state.textContent=error.message;button.disabled=false;}});
  poll();
})();
"""
