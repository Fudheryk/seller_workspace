(() => {
  const DURATION_MS = 90_000;
  const POLL_MS = 100;

  const DONE_STABILITY_MS = 300;
  const PREAMBLE_MAX_LEN = 180;

  const recorder = {
    version: "v5-thinking-aware",

    startedAt: new Date().toISOString(),
    startedPerf: performance.now(),
    url: location.href,

    state: "IDLE",
    generationId: 0,

    events: [],
    generations: [],

    currentGeneration: null,

    lastStopVisible: false,
    lastSendVisible: false,
    lastAnimated: false,

    lastAssistantNode: null,
    lastAssistantText: "",

    lastStatusHasFinished: false,

    doneCandidateAt: null,
    lastTextMutationAt: null,

    observer: null,
    poller: null,
    stopTimer: null,

    stopped: false,
  };

  function now() {
    return {
      iso: new Date().toISOString(),
      t: Math.round(
        performance.now() - recorder.startedPerf
      ),
    };
  }

  function log(type, details = {}) {
    const event = {
      ...now(),
      generationId: recorder.generationId,
      state: recorder.state,
      type,
      ...details,
    };

    recorder.events.push(event);

    console.log(
      `%c[V5] ${type}`,
      "font-weight:bold",
      event
    );

    return event;
  }

  function dispatch(name, detail = {}) {
    window.dispatchEvent(
      new CustomEvent(
        name,
        {
          detail: {
            ...now(),
            generationId:
              recorder.generationId,
            state:
              recorder.state,
            ...detail,
          },
        }
      )
    );
  }

  function setState(next, reason) {
    if (
      recorder.state === next
    ) {
      return;
    }

    const previous =
      recorder.state;

    recorder.state =
      next;

    log(
      "STATE_CHANGE",
      {
        from: previous,
        to: next,
        reason,
      }
    );

    dispatch(
      "gpt:state",
      {
        from: previous,
        to: next,
        reason,
      }
    );
  }

  function isVisible(el) {
    if (!el) {
      return false;
    }

    const style =
      getComputedStyle(el);

    if (
      style.display === "none" ||
      style.visibility === "hidden"
    ) {
      return false;
    }

    const rect =
      el.getBoundingClientRect();

    return (
      rect.width > 0 &&
      rect.height > 0
    );
  }

  function getVisibleButtons() {
    return Array.from(
      document.querySelectorAll(
        "button"
      )
    ).filter(isVisible);
  }

  function normalize(value) {
    return (
      value || ""
    )
      .trim()
      .toLowerCase();
  }

  function getButton(labels) {
    const wanted =
      labels.map(normalize);

    return (
      getVisibleButtons().find(
        btn => {
          const values = [
            btn.getAttribute(
              "aria-label"
            ),
            btn.getAttribute(
              "title"
            ),
            btn.innerText,
          ]
            .map(normalize)
            .filter(Boolean);

          return values.some(
            value =>
              wanted.includes(
                value
              )
          );
        }
      ) || null
    );
  }

  function getStopButton() {
    return getButton([
      "arrêter",
      "stop",
      "stop generating",
      "stop response",
    ]);
  }

  function getSendButton() {
    return getButton([
      "envoyer",
      "send",
    ]);
  }

  function getAssistantNodes() {
    const strict =
      Array.from(
        document.querySelectorAll(
          '[data-markdown-text-style="assistant-message"]'
        )
      );

    if (
      strict.length > 0
    ) {
      return strict;
    }

    return Array.from(
      document.querySelectorAll(
        '[data-message-author-role="assistant"]'
      )
    );
  }

  function getLastAssistantNode() {
    const nodes =
      getAssistantNodes();

    return (
      nodes[
        nodes.length - 1
      ] ||
      null
    );
  }

  function getAssistantText() {
    const node =
      getLastAssistantNode();

    return (
      node?.innerText?.trim() ||
      ""
    );
  }

  function getAssistantHTML() {
    const node =
      getLastAssistantNode();

    return (
      node?.outerHTML ||
      null
    );
  }

  function isAssistantAnimated() {
    const node =
      getLastAssistantNode();

    if (!node) {
      return false;
    }

    return node.hasAttribute(
      "data-markdown-animated"
    );
  }

  function getStatusText() {
    return Array
      .from(
        document.querySelectorAll(
          '[role="status"]'
        )
      )
      .map(
        el =>
          el.textContent?.trim() ||
          ""
      )
      .filter(Boolean)
      .join(" | ");
  }

  function statusHasFinished() {
    const text =
      getStatusText();

    return (
      /réponse terminée/i.test(
        text
      ) ||
      /response complete/i.test(
        text
      ) ||
      /response finished/i.test(
        text
      )
    );
  }

  function tryParseJSON(text) {
    if (!text) {
      return {
        ok: false,
        value: null,
        error: "empty-text",
      };
    }

    try {
      return {
        ok: true,
        value:
          JSON.parse(text),
        error: null,
      };
    } catch (error) {
      return {
        ok: false,
        value: null,
        error:
          String(
            error?.message ||
            error
          ),
      };
    }
  }

  function looksLikeJSON(text) {
    const trimmed =
      text.trim();

    return (
      trimmed.startsWith("{") ||
      trimmed.startsWith("[")
    );
  }

  function looksLikePreamble(text) {
    if (!text) {
      return false;
    }

    const trimmed =
      text.trim();

    if (
      looksLikeJSON(trimmed)
    ) {
      return false;
    }

    return (
      trimmed.length <=
      PREAMBLE_MAX_LEN
    );
  }

  function beginGeneration(reason) {
    recorder.generationId += 1;

    recorder.doneCandidateAt =
      null;

    recorder.lastTextMutationAt =
      null;

    recorder.lastAssistantNode =
      getLastAssistantNode();

    recorder.lastAssistantText =
      getAssistantText();

    recorder.currentGeneration = {
      id:
        recorder.generationId,

      startedAt:
        now(),

      thinkingStartedAt:
        now(),

      preambleStartedAt:
        null,

      streamingStartedAt:
        null,

      finishedAt:
        null,

      startReason:
        reason,

      previousAssistantLength:
        recorder
          .lastAssistantText
          .length,

      preambleText:
        null,

      finalText:
        null,

      finalHTML:
        null,

      parsedJSON:
        null,

      jsonValid:
        null,

      jsonError:
        null,
    };

    recorder.generations.push(
      recorder.currentGeneration
    );

    log(
      "GENERATION_STARTED",
      {
        reason,

        previousAssistantLength:
          recorder
            .lastAssistantText
            .length,
      }
    );

    setState(
      "THINKING",
      reason
    );

    dispatch(
      "gpt:start",
      {
        reason,
      }
    );

    dispatch(
      "gpt:thinking",
      {
        reason,
      }
    );
  }

  function enterPreamble(
    reason,
    text
  ) {
    if (
      recorder.state !==
      "THINKING"
    ) {
      return;
    }

    if (
      recorder.currentGeneration
    ) {
      recorder.currentGeneration
        .preambleStartedAt =
        now();

      recorder.currentGeneration
        .preambleText =
        text;
    }

    log(
      "PREAMBLE_STARTED",
      {
        reason,
        textLength:
          text.length,
        preview:
          text.slice(
            0,
            300
          ),
      }
    );

    setState(
      "PREAMBLE",
      reason
    );

    dispatch(
      "gpt:preamble",
      {
        reason,
        text,
      }
    );
  }

  function startStreaming(
    reason,
    text
  ) {
    if (
      recorder.state !==
        "THINKING" &&
      recorder.state !==
        "PREAMBLE"
    ) {
      return;
    }

    if (
      recorder.currentGeneration
    ) {
      recorder.currentGeneration
        .streamingStartedAt =
        now();
    }

    log(
      "STREAMING_STARTED",
      {
        reason,
        textLength:
          text.length,
        preview:
          text.slice(
            0,
            300
          ),
      }
    );

    setState(
      "STREAMING",
      reason
    );

    dispatch(
      "gpt:streaming",
      {
        reason,
        text,
      }
    );
  }

  function finishGeneration(
    reason
  ) {
    if (
      recorder.state !==
        "THINKING" &&
      recorder.state !==
        "PREAMBLE" &&
      recorder.state !==
        "STREAMING"
    ) {
      return;
    }

    const text =
      getAssistantText();

    const html =
      getAssistantHTML();

    const parsed =
      tryParseJSON(text);

    if (
      recorder.currentGeneration
    ) {
      recorder.currentGeneration
        .finishedAt =
        now();

      recorder.currentGeneration
        .finalText =
        text;

      recorder.currentGeneration
        .finalHTML =
        html;

      recorder.currentGeneration
        .jsonValid =
        parsed.ok;

      recorder.currentGeneration
        .parsedJSON =
        parsed.value;

      recorder.currentGeneration
        .jsonError =
        parsed.error;
    }

    log(
      "GENERATION_FINISHED",
      {
        reason,

        finalTextLength:
          text.length,

        jsonValid:
          parsed.ok,

        jsonError:
          parsed.error,
      }
    );

    setState(
      "DONE",
      reason
    );

    recorder.doneCandidateAt =
      null;

    dispatch(
      "gpt:done",
      {
        reason,

        text,

        html,

        jsonValid:
          parsed.ok,

        json:
          parsed.value,

        jsonError:
          parsed.error,
      }
    );
  }

  function inspectButtons() {
    const stopVisible =
      !!getStopButton();

    const sendVisible =
      !!getSendButton();

    if (
      stopVisible &&
      !recorder.lastStopVisible
    ) {
      log(
        "STOP_BUTTON_APPEARED"
      );

      beginGeneration(
        "stop-button-appeared"
      );
    }

    if (
      !stopVisible &&
      recorder.lastStopVisible
    ) {
      log(
        "STOP_BUTTON_DISAPPEARED"
      );

      if (
        recorder.state ===
          "THINKING" ||
        recorder.state ===
          "PREAMBLE" ||
        recorder.state ===
          "STREAMING"
      ) {
        recorder.doneCandidateAt =
          performance.now();

        log(
          "DONE_CANDIDATE",
          {
            reason:
              "stop-button-disappeared",
          }
        );
      }
    }

    if (
      sendVisible &&
      !recorder.lastSendVisible
    ) {
      log(
        "SEND_BUTTON_APPEARED"
      );
    }

    if (
      !sendVisible &&
      recorder.lastSendVisible
    ) {
      log(
        "SEND_BUTTON_DISAPPEARED"
      );
    }

    recorder.lastStopVisible =
      stopVisible;

    recorder.lastSendVisible =
      sendVisible;
  }

  function inspectAssistant() {
    const node =
      getLastAssistantNode();

    const text =
      getAssistantText();

    const animated =
      isAssistantAnimated();

    if (
      animated !==
      recorder.lastAnimated
    ) {
      log(
        animated
          ? "ASSISTANT_ANIMATION_STARTED"
          : "ASSISTANT_ANIMATION_STOPPED"
      );

      recorder.lastAnimated =
        animated;
    }

    const nodeChanged =
      node !==
      recorder.lastAssistantNode;

    const textChanged =
      text !==
      recorder.lastAssistantText;

    if (
      !nodeChanged &&
      !textChanged
    ) {
      return;
    }

    recorder.lastTextMutationAt =
      performance.now();

    log(
      "ASSISTANT_TEXT_CHANGED",
      {
        nodeChanged,

        previousLength:
          recorder
            .lastAssistantText
            .length,

        currentLength:
          text.length,

        delta:
          text.length -
          recorder
            .lastAssistantText
            .length,

        preview:
          text.slice(
            -300
          ),
      }
    );

    if (
      recorder.state ===
        "THINKING" &&
      text.length > 0
    ) {
      if (
        looksLikePreamble(
          text
        )
      ) {
        enterPreamble(
          animated
            ? "assistant-preamble-animated"
            : "assistant-preamble",

          text
        );
      } else {
        startStreaming(
          looksLikeJSON(text)
            ? "json-started"
            : "assistant-content-started",

          text
        );
      }
    } else if (
      recorder.state ===
        "PREAMBLE" &&
      text.length > 0
    ) {
      if (
        looksLikeJSON(text) ||
        (
          text.length >
          PREAMBLE_MAX_LEN
        )
      ) {
        startStreaming(
          looksLikeJSON(text)
            ? "json-replaced-preamble"
            : "content-replaced-preamble",

          text
        );
      }
    }

    recorder.lastAssistantNode =
      node;

    recorder.lastAssistantText =
      text;
  }

  function inspectStatus() {
    const finished =
      statusHasFinished();

    if (
      finished &&
      !recorder
        .lastStatusHasFinished
    ) {
      log(
        "STATUS_RESPONSE_FINISHED",
        {
          statusText:
            getStatusText(),
        }
      );
    }

    recorder.lastStatusHasFinished =
      finished;
  }

  function inspectDone() {
    if (
      recorder.doneCandidateAt ===
      null
    ) {
      return;
    }

    const nowPerf =
      performance.now();

    const candidateAge =
      nowPerf -
      recorder
        .doneCandidateAt;

    if (
      candidateAge <
      DONE_STABILITY_MS
    ) {
      return;
    }

    if (
      recorder.lastTextMutationAt !==
      null
    ) {
      const textStableFor =
        nowPerf -
        recorder
          .lastTextMutationAt;

      if (
        textStableFor <
        DONE_STABILITY_MS
      ) {
        return;
      }
    }

    const stopVisible =
      !!getStopButton();

    const sendVisible =
      !!getSendButton();

    const animated =
      isAssistantAnimated();

    if (
      !stopVisible &&
      sendVisible &&
      !animated
    ) {
      finishGeneration(
        "stop-gone-send-back-animation-ended"
      );

      return;
    }

    if (stopVisible) {
      recorder.doneCandidateAt =
        null;

      log(
        "DONE_CANDIDATE_CANCELLED",
        {
          reason:
            "stop-button-returned",
        }
      );
    }
  }

  function inspect() {
    inspectButtons();
    inspectAssistant();
    inspectStatus();
    inspectDone();
  }

  recorder.observer =
    new MutationObserver(
      mutations => {
        let relevant =
          false;

        for (
          const mutation of mutations
        ) {
          const target =
            mutation.target
              .nodeType ===
            Node.ELEMENT_NODE
              ? mutation.target
              : mutation.target
                  .parentElement;

          if (!target) {
            continue;
          }

          if (
            target.matches?.(
              '[data-markdown-text-style="assistant-message"]'
            ) ||
            target.closest?.(
              '[data-markdown-text-style="assistant-message"]'
            )
          ) {
            relevant = true;
            break;
          }

          if (
            target.matches?.(
              '[data-message-author-role="assistant"]'
            ) ||
            target.closest?.(
              '[data-message-author-role="assistant"]'
            )
          ) {
            relevant = true;
            break;
          }

          if (
            target.tagName ===
              "BUTTON" ||
            target.closest?.(
              "button"
            )
          ) {
            relevant = true;
            break;
          }

          if (
            target.matches?.(
              '[role="status"]'
            ) ||
            target.closest?.(
              '[role="status"]'
            )
          ) {
            relevant = true;
            break;
          }
        }

        if (relevant) {
          inspect();
        }
      }
    );

  recorder.observer.observe(
    document.body,
    {
      subtree: true,

      childList: true,

      characterData: true,

      attributes: true,

      attributeFilter: [
        "aria-label",
        "aria-live",
        "role",
        "disabled",
        "class",
        "data-message-author-role",
        "data-markdown-text-style",
        "data-markdown-animated",
      ],
    }
  );

  recorder.poller =
    setInterval(
      inspect,
      POLL_MS
    );

  function downloadJSON(payload) {
    const clean = {
      version:
        payload.version,

      startedAt:
        payload.startedAt,

      finishedAt:
        payload.finishedAt,

      durationMs:
        payload.durationMs,

      url:
        payload.url,

      finalState:
        payload.state,

      generationCount:
        payload.generationId,

      generations:
        payload.generations,

      events:
        payload.events,
    };

    const json =
      JSON.stringify(
        clean,
        null,
        2
      );

    const blob =
      new Blob(
        [json],
        {
          type:
            "application/json",
        }
      );

    const objectURL =
      URL.createObjectURL(
        blob
      );

    const anchor =
      document.createElement(
        "a"
      );

    const date =
      new Date()
        .toISOString()
        .replace(
          /[:.]/g,
          "-"
        );

    anchor.href =
      objectURL;

    anchor.download =
      `chatgpt-dom-v5-${date}.json`;

    document.body.appendChild(
      anchor
    );

    anchor.click();

    anchor.remove();

    setTimeout(
      () => {
        URL.revokeObjectURL(
          objectURL
        );
      },
      1000
    );
  }

  function stop() {
    if (
      recorder.stopped
    ) {
      return recorder;
    }

    recorder.stopped =
      true;

    recorder.observer?.disconnect();

    clearInterval(
      recorder.poller
    );

    clearTimeout(
      recorder.stopTimer
    );

    inspect();

    recorder.finishedAt =
      new Date()
        .toISOString();

    recorder.durationMs =
      Math.round(
        performance.now() -
        recorder.startedPerf
      );

    window.__CHATGPT_V5_RECORDING__ =
      recorder;

    console.log(
      "%c[V5] recorder terminé",
      "font-weight:bold;font-size:14px"
    );

    console.table(
      recorder.events.map(
        event => ({
          t:
            event.t,

          generation:
            event.generationId,

          state:
            event.state,

          type:
            event.type,

          from:
            event.from || "",

          to:
            event.to || "",

          reason:
            event.reason || "",
        })
      )
    );

    console.log(
      "État final :",
      recorder.state
    );

    console.log(
      "Nombre de générations :",
      recorder.generationId
    );

    console.log(
      "Données : window.__CHATGPT_V5_RECORDING__"
    );

    try {
      downloadJSON(
        recorder
      );

      console.log(
        "%cJSON V5 téléchargé automatiquement",
        "font-weight:bold"
      );
    } catch (error) {
      console.error(
        "Erreur export JSON :",
        error
      );
    }

    return recorder;
  }

  window.__STOP_CHATGPT_V5_RECORDER__ =
    stop;

  recorder.lastAssistantNode =
    getLastAssistantNode();

  recorder.lastAssistantText =
    getAssistantText();

  recorder.lastStopVisible =
    !!getStopButton();

  recorder.lastSendVisible =
    !!getSendButton();

  recorder.lastAnimated =
    isAssistantAnimated();

  recorder.lastStatusHasFinished =
    statusHasFinished();

  window.__CHATGPT_V5__ = {
    getState() {
      return recorder.state;
    },

    getGenerationId() {
      return recorder.generationId;
    },

    getLastAssistantText() {
      return getAssistantText();
    },

    getCurrentGeneration() {
      return recorder.currentGeneration;
    },

    getAllGenerations() {
      return recorder.generations;
    },

    stop,
  };

  recorder.stopTimer =
    setTimeout(
      stop,
      DURATION_MS
    );

  console.log(
    "%c[ChatGPT V5] listener démarré",
    "font-weight:bold;font-size:14px"
  );

  console.log(
    "Durée : 1 minute 30 secondes"
  );

  console.log(
    "États :"
  );

  console.log(
    "IDLE -> THINKING -> PREAMBLE? -> STREAMING -> DONE"
  );

  console.log(
    "Événements :"
  );

  console.log(
    "gpt:start"
  );

  console.log(
    "gpt:thinking"
  );

  console.log(
    "gpt:preamble"
  );

  console.log(
    "gpt:streaming"
  );

  console.log(
    "gpt:done"
  );

  console.log(
    "API debug : window.__CHATGPT_V5__"
  );

  console.log(
    "Arrêt manuel : __STOP_CHATGPT_V5_RECORDER__()"
  );
})();
