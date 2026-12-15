import { apiFetch, escHtml as esc } from './api.js';

const defaults = {openai:'gpt-6.1-sol',anthropic:'claude-sonnet-4-20250514',google:'gemini-2.0-flash',deepseek:'deepseek-chat'};

export function aiFields(config, prefix) {
  const providers = {
    '': 'Sem IA', chatgpt: 'ChatGPT (meu plano)', openai: 'OpenAI',
    compatible: 'Compatível com OpenAI', anthropic: 'Anthropic', google: 'Google', deepseek: 'DeepSeek',
  };
  const protocols = {auto: 'Automático', responses: 'Responses', chat_completions: 'Chat Completions'};
  const options = (values, selected) => Object.entries(values).map(([key, label]) =>
    `<option value="${key}" ${key === selected ? 'selected' : ''}>${label}</option>`).join('');
  return `<label>Provedor<select id="${prefix}-provider">${options(providers, config.provider)}</select></label>
  <label>Modelo<input id="${prefix}-model" value="${esc(config.model||'')}" placeholder="${defaults[config.provider]||'ID do modelo'}" list="${prefix}-models"><datalist id="${prefix}-models"><option value="gpt-6.1-sol"></option></datalist></label>
  <label>Chave de API<input id="${prefix}-api_key" type="password" autocomplete="new-password" placeholder="Deixe vazio para manter"></label>
  <details id="${prefix}-advanced" class="ai-advanced profile-options" ${config.endpoint||config.provider==='compatible'?'open':''}>
    <summary><i data-icon="sliders-horizontal"></i>Opções avançadas de conexão</summary>
    <label>URL-base ou endpoint completo<input id="${prefix}-endpoint" type="url" value="${esc(config.endpoint||'')}" placeholder="https://servidor.example/v1"></label>
    <label>Protocolo<select id="${prefix}-protocol">${options(protocols, config.protocol || 'auto')}</select></label>
    <small id="${prefix}-destination-hint">O protocolo completa a URL-base. Endpoints completos são usados como informados.</small>
  </details>`;
}

export function readAI(prefix) {
  const value = name => document.getElementById(`${prefix}-${name}`).value.trim();
  if (value('provider') === 'chatgpt') return {provider:'chatgpt',model:value('model')};
  return {provider:value('provider'),model:value('model'),api_key:value('api_key'),endpoint:value('endpoint'),protocol:value('protocol')};
}

export function bindAI(prefix, onChange=()=>{}) {
  const el = name => document.getElementById(`${prefix}-${name}`);
  el('provider').addEventListener('change',()=>{
    el('api_key').value=''; el('endpoint').value=''; el('model').value=''; el('protocol').value='auto';
    el('model').placeholder=defaults[el('provider').value]||'ID do modelo';
    el('advanced').open=el('provider').value==='compatible';
    onChange('A chave fica vinculada a este provedor e servidor.');
  });
  el('endpoint').addEventListener('input',()=>{
    el('api_key').value='';
    onChange('Informe a chave do servidor ou deixe o campo vazio para consultar o cofre.');
  });
  ['model','protocol','api_key'].forEach(name=>el(name).addEventListener('input',()=>onChange('')));
}

export async function testAI(data) {
  const result = await apiFetch('/api/ai/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  if(!result.valid) {
    const error=new Error(result.error?.message||'A IA não concluiu o teste.');
    error.diagnostic=result.error;
    error.context={provider:result.provider,model:result.model,protocol:result.protocol,endpoint:result.endpoint};
    throw error;
  }
  return result;
}

export function credentialStatus(llm) {
  if(llm.provider==='chatgpt') return '';
  if(llm.credential_source==='environment') return `Credencial disponível pela variável ${llm.environment_variable}, restrita a este destino.`;
  return llm.has_api_key ? 'Chave salva no cofre para este destino.' : 'Sem chave salva. Servidores locais podem dispensar a chave.';
}
