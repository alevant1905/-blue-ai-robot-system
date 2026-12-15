"""Extracted verbatim from bluetools.py (see blue/server/pages).

Do not import bluetools here; this module is pure data.
"""

CHAT_HTML = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
    <title>Chat with {{ robot_name }}</title>
    <link rel="stylesheet" href="/assets/blue.css">
    <script src="/assets/blue.js" defer></script>
    <style>
        :root {
            --cream: #faf8f4; --paper: #ffffff; --ink: #1a2e1a; --forest: #4a6b4a;
            --sage: #8fae8f; --slate: #64748b; --blue: #3b82f6; --gold: #d4af37;
            --line: rgba(143,174,143,0.32); --shadow: 0 8px 24px rgba(26,46,26,0.06);
        }
        * { margin: 0; padding: 0; box-sizing: border-box; }
        html, body { height: 100%; }
        body {
            font-family: 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            background: var(--cream); color: var(--ink); line-height: 1.55;
            display: flex; justify-content: center; padding: 32px 20px;
        }
        .container {
            width: 100%; max-width: 820px; height: calc(100vh - 64px);
            background: var(--paper); border: 1px solid var(--line); border-radius: 12px;
            box-shadow: var(--shadow); display: flex; flex-direction: column; overflow: hidden;
        }
        .header { padding: 24px 30px 20px; border-bottom: 1px solid var(--line); }
        .header::before {
            content: ""; display: block; width: 56px; height: 3px;
            background: linear-gradient(90deg, var(--gold), var(--blue)); margin-bottom: 14px;
        }
        .header h1 {
            font-family: 'Playfair Display', Georgia, serif; font-weight: 700;
            font-size: 1.7em; color: var(--ink); letter-spacing: -0.01em;
        }
        .header p { color: var(--slate); font-size: 0.95em; margin-top: 4px; }
        .header a { color: var(--forest); text-decoration: none; font-weight: 500; }
        .header a:hover { color: var(--ink); text-decoration: underline; }
        .messages { flex: 1 1 auto; overflow-y: auto; padding: 28px 30px; display: flex; flex-direction: column; gap: 18px; }
        .row { display: flex; flex-direction: column; max-width: 80%; }
        .row.user { align-self: flex-end; align-items: flex-end; }
        .row.blue { align-self: flex-start; align-items: flex-start; }
        .who {
            font-family: 'IBM Plex Mono', monospace; font-size: 0.68em; text-transform: uppercase;
            letter-spacing: 0.12em; color: var(--slate); margin-bottom: 5px;
        }
        .bubble { padding: 13px 17px; border-radius: 12px; font-size: 0.98em; white-space: pre-wrap; word-wrap: break-word; }
        .row.user .bubble { background: var(--ink); color: #fff; border-bottom-right-radius: 4px; }
        .row.blue .bubble { background: var(--cream); border: 1px solid var(--line); color: var(--ink); border-bottom-left-radius: 4px; }
        .bubble .att {
            display: inline-block; margin-top: 8px; font-family: 'IBM Plex Mono', monospace;
            font-size: 0.78em; opacity: 0.85;
        }
        .row.user .bubble .att { color: #d9e6d9; }
        .empty { color: var(--slate); text-align: center; margin: auto; max-width: 380px; }
        .empty .big { font-family: 'Playfair Display', Georgia, serif; font-size: 1.3em; color: var(--ink); margin-bottom: 8px; }
        .composer { position: relative; border-top: 1px solid var(--line); padding: 14px 22px 16px; background: var(--paper); }
        .chips { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
        .chip {
            display: inline-flex; align-items: center; gap: 8px; background: var(--cream);
            border: 1px solid var(--sage); border-radius: 6px; padding: 5px 10px;
            font-family: 'IBM Plex Mono', monospace; font-size: 0.78em; color: var(--forest);
        }
        .chip.err { border-color: #e2c4be; color: #7a2e22; background: #f7ece9; }
        .chip button { background: none; border: none; color: inherit; cursor: pointer; font-size: 1.1em; line-height: 1; padding: 0; }
        /* The message box and its tools share one card: the box gets the full
           width (three lines to start, growing as you type), the tools sit in a
           row underneath. The old single row put ten buttons beside the box and
           squeezed it to a sliver. */
        .input-card { border: 1px solid var(--sage); border-radius: 14px; background: var(--paper);
                      transition: border-color 0.2s, box-shadow 0.2s; }
        .input-card:focus-within { border-color: var(--forest); box-shadow: 0 0 0 3px rgba(96,165,250,0.14); }
        /* max-height: what the screen can spare, so a long draft on a laptop
           never pushes the conversation out of view (clamp: 200px on old Safari). */
        #input {
            display: block; width: 100%; resize: none; min-height: 96px;
            max-height: 200px; max-height: clamp(96px, calc(100vh - 480px), 360px);
            padding: 14px 16px 6px; border: none; border-radius: 14px 14px 0 0; outline: none;
            font-family: inherit; font-size: 1.02em; line-height: 1.5; color: var(--ink);
            background: transparent; overflow-y: auto;
        }
        #input::placeholder { color: var(--slate); opacity: 1; }
        .input-bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 4px 8px 8px; }
        .tools-more { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
        .tools-more .tl { display: none; }
        .input-bar .morebtn { display: none; position: relative; }
        .morebtn.has-active::after { content: ''; position: absolute; top: 6px; right: 6px; width: 8px; height: 8px;
                                     border-radius: 50%; background: var(--blue); }
        .iconbtn {
            flex-shrink: 0; width: 40px; height: 40px; border-radius: 10px; cursor: pointer;
            border: 1px solid transparent; background: transparent; color: var(--forest);
            font-size: 1.2em; transition: background 0.2s, border-color 0.2s;
            display: inline-flex; align-items: center; justify-content: center;
        }
        .iconbtn:hover { background: var(--cream); border-color: var(--line); }
        .iconbtn svg { width: 21px; height: 21px; stroke: currentColor; fill: none; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; vertical-align: middle; flex: none; }
        .iconbtn.active { background: var(--forest); border-color: var(--forest); color: #fff; }
        /* On midnight the "on" fill is a light blue: dark text reads, white didn't. */
        :root:not([data-theme="light"]) .iconbtn.active,
        :root:not([data-theme="light"]) #camBtn.active,
        :root:not([data-theme="light"]) .tools-more .iconbtn.active .tl { color: #0b1630; }
        .hf-status { margin-top: 10px; font-family: 'IBM Plex Mono', monospace; font-size: 0.78em; color: var(--forest); text-align: center; display: flex; align-items: center; justify-content: center; gap: 8px; }
        .hf-status::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: var(--forest); display: inline-block; }
        .hf-status.voicing::before { background: #e9534e; animation: hf-pulse 0.9s infinite; }
        .hf-status.thinking::before { background: #d4af37; }
        .hf-status.armed::before { background: #3b82f6; }
        @keyframes hf-pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.4; } }
        .hf-mode-btn { display: block; margin: 6px auto 0; background: none; border: 1px solid var(--sage); color: var(--forest); border-radius: 14px; padding: 4px 12px; font-family: 'IBM Plex Mono', monospace; font-size: 0.72em; cursor: pointer; }
        .hf-mode-btn:hover { background: var(--cream); }
        .micbtn { transition: background 0.15s, border-color 0.15s, transform 0.15s; }
        .micbtn.listening { background: #e9534e; border-color: #e9534e; color: #fff; transform: scale(1.08); }
        .micbtn.big { width: 60px; height: 60px; }
        .micbtn.big svg { width: 28px; height: 28px; }
        .sendbtn {
            flex-shrink: 0; height: 40px; padding: 0 22px; margin-left: auto; border-radius: 10px; border: none;
            background: var(--ink); color: #fff; font-weight: 500; font-size: 0.95em; cursor: pointer;
            transition: background 0.2s;
        }
        .sendbtn:hover:not(:disabled) { background: var(--forest); }
        .sendbtn:disabled { background: #c7cdc5; cursor: not-allowed; }
        .typing { font-family: 'IBM Plex Mono', monospace; font-size: 0.8em; color: var(--slate); }
        /* The live preview is a draft: the checks after it can shorten or
           replace it, so it must not look like Blue's final words. */
        .row.blue .bubble.draft { color: var(--slate); }
        .bubble.draft::after { content: " \\00b7  drafting\\2026"; font-family: 'IBM Plex Mono', monospace; font-size: 0.75em; color: var(--slate); }
        .bubble.draft[data-phase="checking"]::after { content: " \\00b7  checking\\2026"; }
        .bubble.sys-error { font-family: 'IBM Plex Mono', monospace; font-size: 0.85em; color: var(--slate); }
        .hint { font-family: 'IBM Plex Mono', monospace; font-size: 0.72em; color: var(--slate); margin-top: 7px; padding-left: 4px; }
        .voice-panel { position: fixed; top: 0; right: 0; bottom: 0; left: 0; background: rgba(26,46,26,0.45);
                       display: flex; align-items: center; justify-content: center; padding: 20px; z-index: 50; }
        .voice-card { background: var(--paper); border: 1px solid var(--line); border-radius: 12px; box-shadow: var(--shadow);
                      width: 100%; max-width: 380px; max-height: 72vh; display: flex; flex-direction: column; overflow: hidden; }
        .voice-head { display: flex; align-items: center; justify-content: space-between; padding: 15px 18px;
                      border-bottom: 1px solid var(--line); font-family: 'Playfair Display', Georgia, serif; font-size: 1.15em; color: var(--ink); }
        .voice-head button { background: none; border: none; font-size: 1.6em; line-height: 1; color: var(--slate); cursor: pointer; padding: 0 4px; }
        .voice-sub { padding: 11px 18px 2px; color: var(--slate); font-size: 0.82em; }
        .voice-list { overflow-y: auto; padding: 10px; }
        .voice-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; width: 100%; text-align: left;
                     background: var(--cream); border: 1px solid var(--line); border-radius: 8px; padding: 13px 14px; margin: 6px 0;
                     cursor: pointer; font-family: inherit; font-size: 0.96em; color: var(--ink); }
        .voice-row.sel { border-color: var(--forest); background: #eef4ee; }
        .voice-row .vn { font-weight: 500; }
        .voice-row.sel .vn:after { content: ' \2713'; color: var(--forest); }
        .voice-row .vl { font-family: 'IBM Plex Mono', monospace; font-size: 0.72em; color: var(--slate); white-space: nowrap; }
        .voice-empty { padding: 18px; color: var(--slate); text-align: center; }
        .voice-search { margin: 8px 18px 2px; border: 1px solid var(--line); border-radius: 8px; padding: 9px 11px;
                        font: inherit; color: var(--ink); background: var(--paper); }
        .voice-section { padding: 11px 5px 2px; font-family: 'IBM Plex Mono', monospace; font-size: 0.7em;
                         letter-spacing: 0.08em; text-transform: uppercase; color: var(--slate); }
        .voice-row .vmeta { display: flex; flex-direction: column; min-width: 0; }
        .voice-row .vtraits { color: var(--slate); font-size: 0.72em; margin-top: 2px; overflow: hidden;
                              text-overflow: ellipsis; white-space: nowrap; }
        .lang-row { display: flex; flex-wrap: wrap; gap: 6px; padding: 6px 18px 10px; border-bottom: 1px solid var(--line); }
        .lang-chip { border: 1px solid var(--line); background: var(--paper); border-radius: 16px; padding: 5px 12px; font-size: 0.82em; cursor: pointer; }
        .lang-chip.sel { border-color: var(--forest); background: #eef4ee; font-weight: 600; }
        .lang-chip:disabled { opacity: 0.55; cursor: progress; }
        /* The pale green of a picked chip or row is the light theme's; on the
           dark one (the default, blue.css) its light text sat on it unread. */
        :root:not([data-theme="light"]) .lang-chip.sel,
        :root:not([data-theme="light"]) .voice-row.sel,
        :root:not([data-theme="light"]) .ctx-item.sel { background: rgba(127,178,255,0.18); }
        /* ---- Speed panel (thinking + context of the shared model) ---- */
        .speed-h { padding: 12px 18px 0; font-weight: 600; font-size: 0.86em; color: var(--ink); }
        .speed-status { padding: 10px 18px 14px; min-height: 1.2em; font-family: 'IBM Plex Mono', monospace;
                        font-size: 0.76em; color: var(--forest); }
        /* ---- Context & focus panel (document picker + location override) ---- */
        .ctx-place { display: flex; gap: 6px; padding: 4px 18px 6px; }
        .ctx-place input { flex: 1; min-width: 0; border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; font-family: inherit; font-size: 0.92em; }
        .ctx-btn { border: 1px solid var(--forest); background: var(--forest); color: #fff; border-radius: 8px; padding: 7px 12px; font-size: 0.85em; cursor: pointer; white-space: nowrap; }
        .ctx-btn.ghost { background: var(--paper); color: var(--slate); border-color: var(--line); }
        .ctx-place-now { padding: 0 18px 6px; color: var(--slate); font-size: 0.8em; min-height: 1em; }
        .ctx-list { overflow-y: auto; padding: 4px 10px; max-height: 38vh; }
        .ctx-folder { font-family: 'IBM Plex Mono', monospace; font-size: 0.72em; color: var(--slate); text-transform: uppercase; letter-spacing: 0.04em; padding: 10px 6px 2px; display: block; }
        label.ctx-folder { cursor: pointer; }
        .ctx-item { display: flex; align-items: flex-start; gap: 10px; padding: 8px 10px; border: 1px solid var(--line); border-radius: 8px; margin: 4px 0; background: var(--cream); cursor: pointer; }
        .ctx-item.sel { border-color: var(--forest); background: #eef4ee; }
        .ctx-item input, .ctx-folder input { margin-top: 3px; flex: none; }
        .ctx-item .ci-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
        .ctx-item .ci-name { font-weight: 500; color: var(--ink); font-size: 0.92em; word-break: break-word; }
        .ctx-item .ci-prev { color: var(--slate); font-size: 0.78em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .ctx-foot { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 18px; border-top: 1px solid var(--line); }
        .ctx-foot #ctxCount { color: var(--slate); font-size: 0.82em; }
        /* ---- Kid mode (Vilda's iPad): bigger, warmer, simpler ---- */
        body.kid { background: linear-gradient(160deg, #fff7ed 0%, #eef6ff 100%); }
        body.kid .container { max-width: 760px; }
        body.kid .header { text-align: center; }
        body.kid .header h1 { font-size: 2.1em; display: inline-flex; align-items: center; gap: 12px; }
        body.kid .header h1 .robot { width: 46px; height: 46px; color: #3b82f6; }
        body.kid .header p { font-size: 1.08em; color: var(--forest); }
        body.kid .messages { font-size: 1.12em; gap: 22px; }
        body.kid .row { max-width: 92%; }
        body.kid .bubble { font-size: 1.15em; border-radius: 20px; padding: 16px 20px; line-height: 1.5; }
        body.kid .row.blue .bubble { background: #fffdf7; border-color: #e7dcc2; }
        body.kid .empty .big { font-size: 1.8em; }
        /* Vilda talks more than she types: her box stays IN the button row
           (it is rendered inside .input-bar for kid mode), so the big mic
           row doesn't eat her conversation. */
        body.kid .input-bar { flex-wrap: nowrap; padding: 8px; }
        body.kid #input { flex: 1 1 auto; width: auto; min-width: 0; min-height: 54px; max-height: 160px;
                          padding: 14px 12px; font-size: 1.12em; border-radius: 12px; }
        body.kid .input-card { border-radius: 18px; }
        body.kid #attachBtn { display: none; }
        body.kid .iconbtn { width: 54px; height: 54px; border-color: var(--sage); }
        body.kid .sendbtn { height: 54px; padding: 0 26px; margin-left: 0; }
        body.kid .micbtn.big { width: 84px; height: 84px; border-width: 2px; }
        body.kid .micbtn.big svg { width: 40px; height: 40px; }
        body.kid .sendbtn { font-size: 1.05em; border-radius: 14px; }
        body.kid .hint { font-size: 0.92em; text-align: center; }
        /* sweet touches */
        body.kid { background: linear-gradient(160deg, #fff1f6 0%, #eef6ff 100%); }
        body.kid .header h1 { color: #c0578f; }
        body.kid .header h1 .robot { color: #ff7eb3; }
        body.kid .empty .big { color: #c0578f; }
        body.kid .row.user .bubble { background: #bfe3ff; color: #143a52; border-bottom-right-radius: 6px; }
        body.kid .row.blue .bubble { box-shadow: 0 2px 9px rgba(192,87,143,0.10); }
        body.kid .composer { border-top: 2px solid #ffe1ec; background: #fffdfb; }
        body.kid .sendbtn { background: #ff7eb3; }
        body.kid .sendbtn:hover:not(:disabled) { background: #f3669f; }
        @keyframes kidbob { 0%, 100% { transform: translateY(0) rotate(-3deg); } 50% { transform: translateY(-4px) rotate(3deg); } }
        body.kid .header h1 .robot { animation: kidbob 2.8s ease-in-out infinite; }
        @keyframes kidpulse { 0% { box-shadow: 0 0 0 0 rgba(255,126,179,0.40); } 70% { box-shadow: 0 0 0 16px rgba(255,126,179,0); } 100% { box-shadow: 0 0 0 0 rgba(255,126,179,0); } }
        body.kid .micbtn.big:not(.listening) { animation: kidpulse 2.4s infinite; }

        /* ---- On-screen Blue face (kid mode): a friend Vilda can SEE react. ----
           The physical robot stays still for her, so this IS "her" Blue: it
           blinks + bobs when idle, perks up when she talks, and moves its mouth
           while Blue reads his reply aloud. Plain HTML/CSS, iOS-12 safe. */
        .blue-face { width: 150px; margin: 8px auto 4px; animation: bfBob 3.4s ease-in-out infinite; }
        .bf-antenna { position: relative; width: 3px; height: 16px; margin: 0 auto -2px; background: #9cc4ff; border-radius: 3px; }
        .bf-dot { position: absolute; top: -7px; left: 50%; width: 11px; height: 11px; margin-left: -5.5px; background: #ffd24a; border-radius: 50%; box-shadow: 0 0 7px rgba(255,210,74,0.85); }
        .bf-head { position: relative; width: 150px; height: 128px; margin: 0 auto; border-radius: 30px; background: linear-gradient(160deg, #6cb0ff 0%, #3b82f6 100%); box-shadow: 0 9px 22px rgba(59,130,246,0.32), inset 0 -6px 14px rgba(0,0,0,0.08); transition: transform .2s; }
        .bf-ear { position: absolute; top: 47px; width: 9px; height: 26px; background: #9cc4ff; border-radius: 6px; }
        .bf-ear.l { left: -7px; } .bf-ear.r { right: -7px; }
        .bf-eye { position: absolute; top: 40px; width: 30px; height: 30px; background: #fff; border-radius: 50%; display: flex; align-items: center; justify-content: center; transform-origin: center; animation: bfBlink 4.6s infinite; box-shadow: inset 0 2px 3px rgba(0,0,0,0.08); }
        .bf-eye.l { left: 30px; } .bf-eye.r { right: 30px; }
        .bf-pupil { width: 14px; height: 14px; background: #15394d; border-radius: 50%; transition: transform .2s; }
        .bf-cheek { position: absolute; top: 75px; width: 16px; height: 9px; background: #ff9ec4; opacity: .7; border-radius: 50%; }
        .bf-cheek.l { left: 31px; } .bf-cheek.r { right: 31px; }
        .bf-mouth { position: absolute; left: 50%; top: 89px; width: 40px; height: 11px; margin-left: -20px; background: #15394d; border-radius: 4px 4px 20px 20px; transition: height .12s, width .12s, border-radius .12s, margin-left .12s; }
        @keyframes bfBob { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-5px); } }
        @keyframes bfBlink { 0%, 90%, 100% { transform: scaleY(1); } 95% { transform: scaleY(0.12); } }
        @keyframes bfTalk { 0% { height: 9px; border-radius: 4px 4px 16px 16px; } 50% { height: 22px; border-radius: 50%; } 100% { height: 9px; border-radius: 4px 4px 16px 16px; } }
        @keyframes bfPulse { 0%, 100% { box-shadow: 0 0 0 0 rgba(255,126,179,0.55); } 50% { box-shadow: 0 0 0 9px rgba(255,126,179,0); } }
        .blue-face.talking .bf-mouth { animation: bfTalk .26s infinite; }
        .blue-face.listening .bf-dot { background: #ff7eb3; animation: bfPulse 1.2s infinite; }
        .blue-face.thinking .bf-pupil { transform: translateY(-3px); }
        .blue-face.thinking .bf-mouth { width: 16px; margin-left: -8px; height: 8px; border-radius: 8px; }
        .blue-face.curious .bf-head { transform: rotate(-5deg); }
        .blue-face.curious .bf-mouth { width: 16px; height: 16px; margin-left: -8px; border-radius: 50%; }

        /* ---- Blue's eyes: the iPad camera preview (kid mode) ---- */
        #eyeBtn.active { background: #ff7eb3; border-color: #ff7eb3; color: #fff; }
        /* Small floating preview (picture-in-picture) so the chat text below it
           stays fully visible. Sits just above the composer, out of the layout. */
        .eye-panel { display: none; position: absolute; right: 12px; bottom: 100%; margin-bottom: 8px; width: 118px; z-index: 60; }
        .eye-panel.on { display: block; }
        .eye-panel video { width: 100%; border-radius: 14px; border: 2px solid #ff7eb3; background: #000; display: block; transform: scaleX(-1); box-shadow: 0 4px 16px rgba(0,0,0,0.22); }
        .eye-panel.rear video { transform: none; }
        .eye-panel .eye-cap { display: none; }
        .eye-tools { position: absolute; top: 5px; right: 5px; display: flex; gap: 4px; }
        .eye-tools button { width: 26px; height: 26px; border-radius: 50%; border: none; background: rgba(0,0,0,0.55); color: #fff; font-size: 0.95em; line-height: 1; cursor: pointer; }
        .eye-tools button:active { background: rgba(0,0,0,0.78); }

        /* ---- Robot camera live preview ("see through my eyes") ---- */
        .navlinks { display: flex; flex-wrap: wrap; gap: 4px 18px; margin-top: 6px; font-size: 0.92em; }
        .navlinks a { color: var(--forest); text-decoration: none; font-weight: 500; white-space: nowrap; }
        .navlinks a:hover { color: var(--ink); text-decoration: underline; }
        #camBtn.active { background: var(--forest); border-color: var(--forest); color: #fff; }
        .cam-panel { position: fixed; top: 0; right: 0; bottom: 0; left: 0; background: rgba(26,46,26,0.45);
                     display: flex; align-items: center; justify-content: center; padding: 14px; z-index: 70; }
        .cam-card { background: var(--paper); border: 1px solid var(--line); border-radius: 12px; box-shadow: var(--shadow);
                    width: 100%; max-width: 560px; display: flex; flex-direction: column; overflow: hidden; }
        .cam-head { display: flex; align-items: center; justify-content: space-between; padding: 12px 16px;
                    border-bottom: 1px solid var(--line); font-family: 'Playfair Display', Georgia, serif; font-size: 1.1em; color: var(--ink); }
        .cam-head button { background: none; border: none; font-size: 1.6em; line-height: 1; color: var(--slate); cursor: pointer; padding: 0 4px; }
        .cam-card img { width: 100%; display: block; background: #000; min-height: 180px; max-height: 52vh; object-fit: contain; }
        .cam-controls { display: flex; align-items: center; justify-content: space-evenly; gap: 12px; padding: 12px 10px 6px; flex-wrap: wrap; }
        .cam-pad { display: flex; flex-direction: column; align-items: center; gap: 4px; }
        .cam-pad > div { display: flex; gap: 4px; }
        .cam-pad button, .cam-zoom button { width: 44px; height: 44px; border-radius: 9px; border: 1px solid var(--sage);
                    background: var(--paper); color: var(--forest); font-size: 1.05em; cursor: pointer; }
        .cam-pad button:active, .cam-zoom button:active { background: var(--cream); border-color: var(--forest); }
        .cam-zoom { display: flex; align-items: center; gap: 10px; }
        .cam-zoom span { font-family: 'IBM Plex Mono', monospace; min-width: 48px; text-align: center; color: var(--ink); }
        .cam-zoom button { font-size: 1.4em; }
        .cam-sub { padding: 4px 14px 12px; color: var(--slate); font-size: 0.8em; text-align: center; }

        /* ---- Conversations: every chat kept, listed down the left ---- */
        body.has-history { padding-left: 292px; }
        .history { position: fixed; top: 0; bottom: 0; left: 0; width: 272px; z-index: 40;
                   display: flex; flex-direction: column; background: var(--paper);
                   border-right: 1px solid var(--line); }
        /* Left padding clears the site menu button blue.js pins to this corner. */
        .hist-head { display: flex; align-items: center; justify-content: space-between;
                     min-height: 72px; padding: 14px 14px 10px 72px; }
        .hist-title { font-family: 'Playfair Display', Georgia, serif; font-weight: 600; font-size: 1.2em; color: var(--ink); }
        .hist-close { display: none; background: none; border: none; font-size: 1.6em; line-height: 1; color: var(--slate); cursor: pointer; padding: 0 4px; }
        .hist-new { margin: 0 14px 10px; padding: 10px 12px; border-radius: 8px; border: 1px solid var(--sage);
                    background: var(--paper); color: var(--forest); font-family: inherit; font-size: 0.92em;
                    font-weight: 500; text-align: left; cursor: pointer; transition: background 0.2s, border-color 0.2s; }
        .hist-new:hover { background: var(--mg-glass, var(--cream)); border-color: var(--forest); }
        .hist-list { flex: 1 1 auto; overflow-y: auto; padding: 0 8px 18px; }
        .hist-group { font-family: 'IBM Plex Mono', monospace; font-size: 0.68em; text-transform: uppercase;
                      letter-spacing: 0.12em; color: var(--slate); padding: 14px 10px 4px; }
        .hist-item { display: flex; align-items: stretch; border-radius: 8px; margin: 1px 0; }
        .hist-item:hover { background: var(--mg-glass, var(--cream)); }
        .hist-item.active { background: var(--mg-glass2, #eef4ee); }
        .hist-open { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; padding: 8px 4px 8px 10px;
                     background: none; border: none; text-align: left; cursor: pointer; font-family: inherit; color: var(--ink); }
        .hist-open .ht { font-size: 0.9em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .hist-item.active .ht { font-weight: 500; }
        .hist-open .hm { font-family: 'IBM Plex Mono', monospace; font-size: 0.68em; color: var(--slate); }
        .hist-del { flex: none; width: 30px; background: none; border: none; color: var(--slate); font-size: 1.15em;
                    cursor: pointer; opacity: 0; border-radius: 6px; }
        .hist-item:hover .hist-del, .hist-item.active .hist-del, .hist-del:focus { opacity: 1; }
        .hist-del:hover { color: var(--ink); }
        .hist-empty { color: var(--slate); font-size: 0.85em; padding: 10px; }
        .hist-scrim { display: none; position: fixed; top: 0; right: 0; bottom: 0; left: 0; z-index: 85; background: rgba(26,46,26,0.35); }
        .navlinks a.hist-toggle { display: none; }
        @media (hover: none) { .hist-del { opacity: 0.6; } }
        /* Narrow screens: the list becomes a drawer behind "Conversations". */
        @media (max-width: 860px) {
            body.has-history { padding-left: 20px; }
            .history { z-index: 90; width: min(300px, 86vw); background: var(--cream);
                       transform: translateX(-100%); transition: transform 0.2s ease; }
            body.hist-drawer-out .history { transform: none; box-shadow: 0 0 40px rgba(26,46,26,0.25); }
            body.hist-drawer-out .hist-scrim { display: block; }
            .hist-close { display: block; }
            .navlinks a.hist-toggle { display: inline; }
        }
        /* Short screens (a phone held sideways): the chat fills the screen and
           the header shrinks, or the messages get no room at all. */
        /* Just above the sidebar breakpoint the chat column is ~550px wide:
           slimmer buttons keep the tools and Send on one row. */
        @media (min-width: 641px) and (max-width: 920px) {
            .input-bar, .tools-more { gap: 2px; }
            .input-bar .iconbtn { width: 36px; }
        }
        @media (max-height: 520px) {
            html { scroll-behavior: auto; }
            body, body.has-history { padding: 0; }
            .container { height: 100vh; height: 100dvh; max-width: 100%; border: none; border-radius: 0; }
            .header { padding: 8px calc(64px + env(safe-area-inset-right)) 6px calc(68px + env(safe-area-inset-left)) !important; }
            .header::before, .header p { display: none; }
            .header h1 { font-size: 1.15em !important; }
            .navlinks { flex-wrap: nowrap; overflow-x: auto; -webkit-overflow-scrolling: touch; scrollbar-width: none; }
            .navlinks::-webkit-scrollbar { display: none; }
            /* Held sideways, the notch takes a strip off one side. */
            .messages { padding-left: max(16px, env(safe-area-inset-left)); padding-right: max(16px, env(safe-area-inset-right)); }
            .composer { padding: 8px calc(10px + env(safe-area-inset-right)) calc(8px + env(safe-area-inset-bottom))
                                 calc(10px + env(safe-area-inset-left)); }
            #input { min-height: 52px; max-height: 32vh; }
            .hint { display: none; }
            .blue-theme-toggle { top: 8px; bottom: auto !important; right: calc(10px + env(safe-area-inset-right)) !important;
                                 width: 40px; height: 40px; }
            .blue-nav-fab { top: 8px !important; }
        }
        /* Phone (iPhone): full-screen chat. These rules come LAST so they beat
           the base rules above — at the top of the sheet they lost to them and
           most never applied. The header is one compact block clear of the
           menu button (left) and the theme button (moved top right, off Send);
           the rarely used tools fold into "More". */
        @media (max-width: 640px) {
            html { scroll-behavior: auto; }   /* the keyboard snap-back must jump, not glide */
            body, body.has-history { padding: 0; }
            body { overscroll-behavior: none; }
            .container { height: 100vh; height: 100dvh; max-width: 100%; border: none; border-radius: 0; }
            html.vv .container { height: var(--app-h); }
            .header { padding: calc(10px + env(safe-area-inset-top)) 60px 8px 66px !important; }
            .header::before { display: none; }
            .header h1 { font-size: 1.2em !important; line-height: 1.25; }
            .header p { display: none; }
            .navlinks { flex-wrap: nowrap; overflow-x: auto; -webkit-overflow-scrolling: touch;
                        scrollbar-width: none; gap: 4px 16px; margin-top: 4px; padding-bottom: 2px; font-size: 0.9em; }
            .navlinks::-webkit-scrollbar { display: none; }
            .messages { padding: 14px 12px; gap: 14px; overscroll-behavior: contain; }
            .row { max-width: 90%; }
            .bubble { padding: 11px 14px; }
            .composer { padding: 8px 8px calc(8px + env(safe-area-inset-bottom)); }
            html.kb-open .composer { padding-bottom: 8px; }
            .input-card { border-radius: 16px; }
            /* iOS zooms the page on focus when an input's font is < 16px. */
            #input { font-size: 16px; min-height: 68px; max-height: 34vh; padding: 12px 14px 4px; }
            /* With the keyboard up, vh still counts the hidden half of the screen. */
            html.vv.kb-open #input { max-height: calc(var(--app-h) * 0.3); }
            .input-bar { padding: 2px 6px 6px; gap: 4px; }
            .iconbtn { width: 42px; height: 42px; }
            .sendbtn { height: 42px; padding: 0 18px; }
            .input-bar .morebtn { display: inline-flex; }
            .morebtn[aria-expanded="true"] { background: var(--cream); border-color: var(--line); }
            /* "More": the tools drop into a labelled two-column tray under the row. */
            .tools-more { display: none; order: 20; flex-basis: 100%; }
            .composer.more-open .tools-more { display: grid; grid-template-columns: 1fr 1fr; grid-gap: 6px;
                                              padding: 6px 2px 2px; border-top: 1px solid var(--line); margin-top: 4px; }
            .tools-more .iconbtn { width: auto; height: 44px; justify-content: flex-start; padding: 0 12px;
                                   border-color: var(--line); font-size: 0.92em; }
            .tools-more .iconbtn svg { margin-right: 10px; }
            .tools-more .tl { display: inline; color: var(--ink); font-family: inherit; }
            .tools-more .iconbtn.active .tl { color: #fff; }
            /* Vilda's iPad in Split View: nothing of hers hides behind "More";
               her box takes the first row, the buttons wrap under it. */
            body.kid .input-bar { flex-wrap: wrap; }
            body.kid .input-bar .morebtn { display: none; }
            body.kid .tools-more { display: flex; order: 0; flex-basis: auto; }
            body.kid #input { flex-basis: 100%; order: -1; }
            .hint { display: none; }
            .cam-card { max-width: 100%; }
            .voice-card { max-height: 82vh; }
            .blue-theme-toggle { top: calc(10px + env(safe-area-inset-top)); bottom: auto !important; right: 10px !important;
                                 width: 40px; height: 40px; }
        }
    </style>
</head>
<body class="{{ 'kid' if kid else 'has-history' }}">
    {% if not kid %}
    <aside class="history" id="history" aria-label="Conversations">
        <div class="hist-head">
            <h2 class="hist-title">Conversations</h2>
            <button class="hist-close" id="histClose" aria-label="Close conversations">&times;</button>
        </div>
        <button class="hist-new" id="histNew">+ New chat</button>
        <div class="hist-list" id="histList"><div class="hist-empty">Loading&hellip;</div></div>
    </aside>
    <div class="hist-scrim" id="histScrim"></div>
    {% endif %}
    <div class="container">
        <div class="header">
            {% if kid %}
            <h1><svg class="robot" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="8" width="14" height="11" rx="3"/><path d="M12 5.4v2.6"/><circle cx="12" cy="4" r="1.4"/><circle cx="9.6" cy="13" r="1.1"/><circle cx="14.4" cy="13" r="1.1"/><path d="M9.8 16.3h4.4"/><path d="M5 12H3.4M19 12h1.6"/></svg> Hi! I'm {{ robot_name }}</h1>
            <p>I'm so happy you're here! Tap the big mic and let's talk. &#128153;</p>
            {% else %}
            <h1>Chat with {{ robot_name }}</h1>
            <p>Type to talk with {{ robot_name }}, and attach images or documents to share.</p>
            <div class="navlinks"><a href="#" class="hist-toggle" id="histOpen">Conversations</a><a href="/">&larr; Home</a>{% if continuity_href %}<a href="{{ continuity_href }}">Continuity</a>{% endif %}<a href="/duet">Duet</a><a href="/calendar">Calendar</a><a href="/contacts">Contacts</a><a href="/visual">Visual Memory</a><a href="/documents">Documents</a></div>
            {% endif %}
        </div>
        {% if kid %}
        <div class="blue-face" id="blueFace" aria-hidden="true">
            <div class="bf-antenna"><span class="bf-dot"></span></div>
            <div class="bf-head">
                <span class="bf-ear l"></span><span class="bf-ear r"></span>
                <div class="bf-eye l"><span class="bf-pupil"></span></div>
                <div class="bf-eye r"><span class="bf-pupil"></span></div>
                <span class="bf-cheek l"></span><span class="bf-cheek r"></span>
                <div class="bf-mouth"></div>
            </div>
        </div>
        {% endif %}
        <div class="messages" id="messages">
            <div class="empty" id="empty">
                {% if kid %}
                <div class="big">Hi Vilda! &#128153;</div>
                <div>I'm so happy to see you! Tap the big microphone and let's chat.</div>
                {% else %}
                <div class="big">Say hello to {{ robot_name }}</div>
                <div>Ask {{ robot_name }} anything, or attach a photo and ask what they see. Attach a document and ask about it.</div>
                {% endif %}
            </div>
        </div>
        <div class="composer" id="composer">
            <div class="chips" id="chips"></div>
            <div class="input-card">
            {% if not kid %}
            <textarea id="input" placeholder="Message {{ robot_name }}..." rows="1" enterkeyhint="send" aria-label="Message {{ robot_name }}"></textarea>
            {% endif %}
            <div class="input-bar">
                <input type="file" id="fileInput" multiple style="display:none"
                       accept=".png,.jpg,.jpeg,.gif,.bmp,.webp,.tiff,.pdf,.doc,.docx,.txt,.md,.csv,.json,.xml,.html,.rtf,.pptx,.xlsx">
                <button class="iconbtn" id="attachBtn" title="Attach files" aria-label="Attach files">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 11.5 12.6 19.9a5.5 5.5 0 0 1-7.8-7.8l8.5-8.5a3.7 3.7 0 0 1 5.2 5.2l-8.5 8.5a1.8 1.8 0 0 1-2.6-2.6l7.8-7.8"/></svg>
                </button>
                <button class="iconbtn micbtn" id="micBtn" title="Tap and talk to {{ robot_name }}" aria-label="Talk to {{ robot_name }}">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v5a3 3 0 0 0 3 3z"/><path d="M6 11a6 6 0 0 0 12 0"/><path d="M12 17v4"/></svg>
                </button>
                {% if kid %}
                <textarea id="input" placeholder="Message {{ robot_name }}..." rows="1" enterkeyhint="send" aria-label="Message {{ robot_name }}"></textarea>
                {% endif %}
                <button class="iconbtn morebtn" id="moreBtn" type="button" title="More tools" aria-label="More tools" aria-expanded="false" aria-controls="toolsMore">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5.5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="18.5" cy="12" r="1.3"/></svg>
                </button>
                <div class="tools-more" id="toolsMore">
                {% if not kid %}
                <button class="iconbtn" id="camBtn" title="See through {{ robot_name }}'s camera" aria-label="Live camera preview" aria-pressed="false">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 8h3.2L9 5.5h6L16.8 8H20a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.4"/></svg><span class="tl">Camera</span>
                </button>
                <button class="iconbtn" id="researchBtn" title="Research mode: {{ robot_name }} searches the web before answering" aria-label="Toggle web research" aria-pressed="false">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="M15.8 15.8 21 21"/></svg><span class="tl">Web research</span>
                </button>
                <button class="iconbtn" id="wikiBtn" title="Consult Wikipedia: {{ robot_name }} reads the encyclopedia on your topic before answering" aria-label="Toggle Wikipedia consult" aria-pressed="false">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6.5C10.5 5 8 4.5 4.5 5v13c3.5-.5 6 0 7.5 1.5 1.5-1.5 4-2 7.5-1.5V5C16 4.5 13.5 5 12 6.5z"/><path d="M12 6.5v13"/></svg><span class="tl">Wikipedia</span>
                </button>
                <button class="iconbtn" id="contextBtn" title="Focus {{ robot_name }} on specific library documents" aria-label="Focus &amp; place: library documents and location" aria-pressed="false">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 3 8l9 5 9-5-9-5z"/><path d="M3 13l9 5 9-5"/></svg><span class="tl">Focus &amp; place</span>
                </button>
                <button class="iconbtn" id="speedBtn" type="button" title="Speed: which model server answers, whether the robots think first, and how much context the model holds" aria-label="Speed: model server, thinking and context">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13 2 4.5 13.5H11L10 22l8.5-11.5H12L13 2z"/></svg><span class="tl">Speed</span>
                </button>
                {% endif %}
                {% if kid %}
                <button class="iconbtn" id="eyeBtn" title="Let Blue look through the camera" aria-label="Blue's eyes" aria-pressed="false">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/></svg><span class="tl">Blue's eyes</span>
                </button>
                {% endif %}
                <button class="iconbtn" id="hfBtn" title="Hands-free: say '{{ robot_name }}' to start" aria-label="Hands-free listening" aria-pressed="false">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.5 10c0-3 2.5-5.5 5.5-5.5s5.5 2.5 5.5 5.5v3.5a3 3 0 0 1-3 3h-1"/><path d="M6.5 10v2.5a3 3 0 0 0 2 2.8"/><path d="M9.5 18c.7.8 1.7 1.4 3 1.4"/></svg><span class="tl">Hands-free</span>
                </button>
                <button class="iconbtn" id="voiceBtn" title="Choose {{ robot_name }}'s voice" aria-label="Choose {{ robot_name }}'s voice">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="3.5"/><path d="M5.5 20c0-3.6 3-5.5 6.5-5.5s6.5 1.9 6.5 5.5"/></svg><span class="tl">Voice</span>
                </button>
                <button class="iconbtn" id="speakBtn" title="{{ robot_name }} reads answers out loud" aria-label="Read aloud: spoken replies" aria-pressed="false">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16 8a5 5 0 0 1 0 8"/></svg><span class="tl">Read aloud</span>
                </button>
                <button class="iconbtn" id="connHeadBtn" title="Drive {{ robot_name }}'s head from this device's USB-C port" aria-label="Connect a USB-C head" aria-pressed="false" style="display:none">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="2.5" width="6" height="7" rx="1.5"/><path d="M11 9.5v3"/><path d="M13 9.5v3"/><path d="M8 12.5h8v3.5a4 4 0 0 1-8 0z"/><path d="M12 20v2"/></svg><span class="tl">USB-C head</span>
                </button>
                </div>
                <button class="sendbtn" id="sendBtn">Send</button>
            </div>
            </div>
            {% if kid %}
            <div class="eye-panel" id="eyePanel">
                <video id="eyeVid" playsinline muted autoplay></video>
                <div class="eye-tools">
                    <button id="eyeFlip" title="Flip camera" aria-label="Flip camera">&#8635;</button>
                    <button id="eyeClose" title="Close Blue's eyes" aria-label="Close camera">&times;</button>
                </div>
                <div class="eye-cap">Tap the eye and I'll look! &#128064;</div>
            </div>
            <canvas id="eyeCanvas" style="display:none"></canvas>
            {% endif %}
            <div class="hint">Enter to send &middot; Shift+Enter for a new line</div>
            <div id="hfStatus" class="hf-status" style="display:none"></div>
            <button id="hfModeBtn" class="hf-mode-btn" style="display:none" type="button">Mode: say "{{ robot_name }}" first</button>
        </div>
    </div>

    <div class="voice-panel" id="voicePanel" style="display:none">
        <div class="voice-card">
            <div class="voice-head"><span>{{ robot_name }} &mdash; language &amp; voice</span><button id="voiceClose" aria-label="Close">&times;</button></div>
            <div class="voice-sub">Which language are we speaking? Auto means {{ robot_name }} guesses from each clip; picking one helps the robot hear and answer in it reliably.</div>
            <div class="lang-row" id="langRow"></div>
            <div class="voice-sub">Neural voices work on every device and send only the spoken reply text to Microsoft's online speech service. Tap one to preview it; the check mark is what {{ robot_name }} uses.</div>
            <input class="voice-search" id="voiceSearch" type="search" placeholder="Search voices, regions, or styles" autocomplete="off">
            <div class="voice-list" id="voiceList"></div>
        </div>
    </div>

    {% if not kid %}
    <div class="voice-panel" id="speedPanel" style="display:none">
        <div class="voice-card">
            <div class="voice-head"><span>Speed &mdash; model, thinking &amp; context</span><button id="speedClose" aria-label="Close">&times;</button></div>
            <div class="voice-sub">One model answers Blue, Hexia and Casper, so these are theirs together. They hold from the next message.</div>
            <div class="speed-h">Model server</div>
            <div class="lang-row" id="speedServer"></div>
            <div class="voice-sub" id="speedServerNote"></div>
            <div class="speed-h">Thinking first</div>
            <div class="lang-row" id="speedThinking"></div>
            <div class="voice-sub" id="speedThinkingNote"></div>
            <div class="speed-h">Context the model holds</div>
            <div class="lang-row" id="speedContext"></div>
            <div class="voice-sub" id="speedContextNote"></div>
            <div class="speed-status" id="speedStatus" role="status" aria-live="polite"></div>
        </div>
    </div>
    {% endif %}

    {% if not kid %}
    <div class="cam-panel" id="camPanel" style="display:none">
        <div class="cam-card">
            <div class="cam-head"><span>{{ robot_name }}'s camera &mdash; live</span><button id="camClose" aria-label="Close camera preview">&times;</button></div>
            <img id="camStream" alt="Live camera view">
            <div class="cam-controls">
                <div class="cam-pad" aria-label="Pan and tilt the camera">
                    <button data-look="up" title="Pan the camera up">&#9650;</button>
                    <div>
                        <button data-look="left" title="Pan the camera left">&#9664;</button>
                        <button data-look="center" title="Re-center the camera">&#8962;</button>
                        <button data-look="right" title="Pan the camera right">&#9654;</button>
                    </div>
                    <button data-look="down" title="Pan the camera down">&#9660;</button>
                </div>
                <div class="cam-zoom" aria-label="Camera zoom">
                    <button id="camZoomOut" title="Zoom out">&minus;</button>
                    <span id="camZoomVal">1&times;</span>
                    <button id="camZoomIn" title="Zoom in">+</button>
                </div>
            </div>
            <div class="cam-sub">The arrows pan the camera lens itself (it zooms to 2&times; first &mdash; panning moves the zoom window). Line up the view, then just ask &mdash; &ldquo;what do you see?&rdquo; captures exactly this.</div>
        </div>
    </div>
    {% endif %}

    {% if not kid %}
    <div class="voice-panel" id="contextPanel" style="display:none">
        <div class="voice-card">
            <div class="voice-head"><span>{{ robot_name }} &mdash; context &amp; focus</span><button id="contextClose" aria-label="Close">&times;</button></div>
            <div class="voice-sub">Where are we? {{ robot_name }} assumes you're home; set a place when you're somewhere else.</div>
            <div class="ctx-place">
                <input type="text" id="placeInput" placeholder="e.g. the cottage" autocomplete="off">
                <button class="ctx-btn" id="placeSet">Set</button>
                <button class="ctx-btn ghost" id="placeHome">Back home</button>
            </div>
            <div class="ctx-place-now" id="placeNow"></div>
            <div class="voice-sub">Focus documents &mdash; pick what {{ robot_name }} should treat as his authoritative knowledge for this chat. Nothing checked = his whole library.</div>
            <div class="ctx-list" id="ctxList"><div class="voice-empty">Loading your library&hellip;</div></div>
            <div class="ctx-foot">
                <span id="ctxCount">No documents focused</span>
                <button class="ctx-btn ghost" id="ctxClear">Clear</button>
            </div>
        </div>
    </div>
    {% endif %}

    <script src="/js/ohbot-heads.js"></script>
    <script>window.BLUE_PAGE = {"robot": {{ robot_json|safe }}, "secureUrl": {{ (secure_url_json or '""')|safe }}, "hfSens": {{ hf_sens|default(5) }}};</script>
    <script src="/assets/js/chat.js"></script>
</body>
</html>
"""
