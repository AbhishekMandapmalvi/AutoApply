const speechErrors = {
  'audio-capture': 'Não foi possível acessar um microfone. Confira se ele está conectado.',
  'language-not-supported': 'O reconhecimento em português do Brasil não está disponível neste navegador.',
  'network': 'O serviço de ditado do navegador está indisponível. Tente novamente ou digite a resposta.',
  'no-speech': 'Nenhuma fala foi detectada. Tente ditar de novo ou digite a resposta.',
  'not-allowed': 'Permita o uso do microfone nas configurações do navegador para ditar.',
  'service-not-allowed': 'O navegador bloqueou o serviço de ditado. Você pode digitar a resposta.',
};
const startError = 'Não foi possível iniciar o ditado. Tente novamente ou digite a resposta.';
const maxLengthMessage = 'A resposta atingiu o limite de caracteres. Revise o texto antes de responder.';

export function bindInterviewDictation({answer, button, status}) {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    status.textContent = 'O ditado não está disponível neste navegador. Você pode digitar a resposta.';
    return {cancel() {}};
  }

  button.hidden = false;
  document.getElementById('interview-dictation-privacy').hidden = false;
  let active;
  let stopping = false;

  function reset(message = '') {
    active = undefined;
    stopping = false;
    button.setAttribute('aria-pressed', 'false');
    button.textContent = 'Ditar resposta';
    status.textContent = message;
  }

  function cancel(message = '') {
    const recognition = active;
    reset(message);
    if (recognition) recognition.abort();
  }

  function finish() {
    if (stopping) return;
    stopping = true;
    status.textContent = 'Finalizando o ditado…';
    active.stop();
  }

  function record() {
    if (answer.value.length >= answer.maxLength) {
      status.textContent = maxLengthMessage;
      return;
    }

    const recognition = new SpeechRecognition();
    recognition.lang = 'pt-BR';
    recognition.continuous = true;
    recognition.interimResults = false;
    let addedText = false;
    recognition.onstart = () => {
      if (active === recognition && !stopping) status.textContent = 'Ouvindo… Fale sua resposta.';
    };
    recognition.onresult = event => {
      if (active !== recognition) return;
      const transcript = Array.from(event.results).slice(event.resultIndex)
        .filter(result => result.isFinal).map(result => result[0].transcript.trim())
        .filter(Boolean).join(' ');
      if (!transcript) return;

      const current = answer.value;
      const prefix = current && !/\s$/.test(current) ? ' ' : '';
      const remaining = Math.max(0, answer.maxLength - current.length);
      const text = (prefix + transcript).slice(0, remaining).trimEnd();
      if (text) {
        answer.setRangeText(text, current.length, current.length, 'preserve');
        answer.dispatchEvent(new Event('input', {bubbles: true}));
        addedText = true;
      }
      if (text.length < prefix.length + transcript.length || answer.value.length >= answer.maxLength) {
        cancel(maxLengthMessage);
      }
    };
    recognition.onerror = event => {
      if (active === recognition) reset(speechErrors[event.error] || startError);
    };
    recognition.onend = () => {
      if (active === recognition) reset(addedText
        ? 'Ditado concluído. Revise o texto antes de responder.'
        : 'Ditado encerrado sem transcrição.');
    };

    active = recognition;
    button.setAttribute('aria-pressed', 'true');
    button.textContent = 'Parar ditado';
    status.textContent = 'Iniciando o microfone…';
    recognition.start();
  }

  button.addEventListener('click', () => {
    try {
      if (active) finish();
      else record();
    } catch (error) {
      reset(error.name === 'NotAllowedError' ? speechErrors['not-allowed'] : startError);
    }
  });

  const panel = button.closest('[role="tabpanel"]');
  new MutationObserver(() => {
    if (panel.hidden && active) cancel();
  }).observe(panel, {attributes: true, attributeFilter: ['hidden']});
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && active) cancel();
  });

  return {cancel};
}
