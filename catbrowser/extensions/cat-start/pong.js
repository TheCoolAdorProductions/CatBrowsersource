/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

"use strict";

(() => {
  const W = 800;
  const H = 500;
  const PADDLE_W = 15;
  const PADDLE_H = 94;
  const PADDLE_X = 42;
  const BOT_X = W - PADDLE_X - PADDLE_W;
  const BALL_SIZE = 15;
  const WIN_SCORE = 7;
  const PLAYER_SPEED = 760;
  const BOT_SPEED = 390;
  const START_SPEED = 330;
  const MAX_SPEED = 760;
  const SERVE_DELAY = 0.85;

  const canvas = document.getElementById("pong-canvas");
  const ctx = canvas.getContext("2d");
  const scorePlayerEl = document.getElementById("score-player");
  const scoreBotEl = document.getElementById("score-bot");
  const phaseLabelEl = document.getElementById("phase-label");
  const overlayEl = document.getElementById("overlay");
  const overlayKickerEl = document.getElementById("overlay-kicker");
  const overlayTitleEl = document.getElementById("overlay-title");
  const overlayTextEl = document.getElementById("overlay-text");
  const overlayButton = document.getElementById("overlay-button");
  const pauseButton = document.getElementById("pause-button");
  const restartButton = document.getElementById("restart-button");

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = W * dpr;
  canvas.height = H * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const state = {
    phase: "idle", // idle | serving | playing | paused | over
    playerY: H / 2 - PADDLE_H / 2,
    botY: H / 2 - PADDLE_H / 2,
    playerTargetY: H / 2 - PADDLE_H / 2,
    playerScore: 0,
    botScore: 0,
    ball: { x: W / 2, y: H / 2, vx: 0, vy: 0, speed: START_SPEED },
    serveTimer: 0,
    serveDirection: 1,
    lastTime: 0,
    keys: new Set(),
    botNoise: 0,
  };

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function setOverlay({ kicker, title, text, button }) {
    overlayKickerEl.textContent = kicker;
    overlayTitleEl.textContent = title;
    overlayTextEl.textContent = text;
    overlayButton.textContent = button;
    overlayEl.hidden = false;
  }

  function hideOverlay() {
    overlayEl.hidden = true;
  }

  function updateScoreboard() {
    scorePlayerEl.textContent = String(state.playerScore);
    scoreBotEl.textContent = String(state.botScore);
  }

  function setPhase(phase) {
    state.phase = phase;
    pauseButton.disabled = phase === "idle" || phase === "over";

    switch (phase) {
      case "idle":
        phaseLabelEl.textContent = "Ready when you are";
        pauseButton.textContent = "Pause";
        setOverlay({
          kicker: "Cat Bot is waiting",
          title: "Ready for a rally?",
          text: "Defend the left side. The Cat Bot guards the right. Everything here runs locally.",
          button: "Start match",
        });
        break;
      case "serving":
        phaseLabelEl.textContent = "Get ready…";
        pauseButton.textContent = "Pause";
        hideOverlay();
        break;
      case "playing":
        phaseLabelEl.textContent = "Rally!";
        pauseButton.textContent = "Pause";
        hideOverlay();
        break;
      case "paused":
        phaseLabelEl.textContent = "Paused";
        pauseButton.textContent = "Resume";
        setOverlay({
          kicker: "Take a breather",
          title: "Game paused",
          text: "The Cat Bot will wait. Press Space or Resume when you are ready.",
          button: "Resume",
        });
        break;
      case "over": {
        const playerWon = state.playerScore >= WIN_SCORE;
        phaseLabelEl.textContent = playerWon ? "You win!" : "Cat Bot wins";
        pauseButton.textContent = "Pause";
        setOverlay({
          kicker: playerWon ? "Purr-fect rally" : "Better luck next serve",
          title: playerWon ? "You beat the Cat Bot!" : "The Cat Bot took this one",
          text: playerWon
            ? `Final score ${state.playerScore}–${state.botScore}. Want another match?`
            : `Final score ${state.playerScore}–${state.botScore}. Adjust your paddle and try again.`,
          button: "Play again",
        });
        break;
      }
    }
  }

  function centerBall() {
    state.ball.x = W / 2 - BALL_SIZE / 2;
    state.ball.y = H / 2 - BALL_SIZE / 2;
    state.ball.vx = 0;
    state.ball.vy = 0;
    state.ball.speed = START_SPEED;
  }

  function resetPositions() {
    state.playerY = H / 2 - PADDLE_H / 2;
    state.botY = H / 2 - PADDLE_H / 2;
    state.playerTargetY = state.playerY;
    state.keys.clear();
    centerBall();
  }

  function serveBall() {
    centerBall();
    const angle = (Math.random() * 0.7 - 0.35) * Math.PI * 0.42;
    const direction = state.serveDirection;
    state.serveDirection *= -1;
    state.ball.vx = Math.cos(angle) * START_SPEED * direction;
    state.ball.vy = Math.sin(angle) * START_SPEED;
    state.botNoise = (Math.random() - 0.5) * 44;
    state.phase = "serving";
    state.serveTimer = SERVE_DELAY;
    setPhase("serving");
  }

  function startMatch() {
    state.playerScore = 0;
    state.botScore = 0;
    state.serveDirection = Math.random() < 0.5 ? 1 : -1;
    resetPositions();
    updateScoreboard();
    serveBall();
    state.lastTime = performance.now();
    canvas.focus({ preventScroll: true });
  }

  function togglePause() {
    if (state.phase === "idle" || state.phase === "over") {
      startMatch();
    } else if (state.phase === "paused") {
      state.phase = "playing";
      state.lastTime = performance.now();
      setPhase("playing");
    } else if (state.phase === "playing" || state.phase === "serving") {
      state.phase = "paused";
      setPhase("paused");
    }
  }

  function restartMatch() {
    startMatch();
  }

  function playerScored() {
    state.playerScore += 1;
    updateScoreboard();
    if (state.playerScore >= WIN_SCORE) {
      setPhase("over");
      return;
    }
    state.serveDirection = -1;
    serveBall();
  }

  function botScored() {
    state.botScore += 1;
    updateScoreboard();
    if (state.botScore >= WIN_SCORE) {
      setPhase("over");
      return;
    }
    state.serveDirection = 1;
    serveBall();
  }

  function bounceOffPaddle(paddleX, paddleY, isPlayer) {
    const ball = state.ball;
    const ballCenterY = ball.y + BALL_SIZE / 2;
    const paddleCenterY = paddleY + PADDLE_H / 2;
    const offset = clamp((ballCenterY - paddleCenterY) / (PADDLE_H / 2), -1, 1);
    const maxBounceAngle = (Math.PI / 3) * 0.92;
    const angle = offset * maxBounceAngle;
    const direction = isPlayer ? 1 : -1;

    ball.speed = Math.min(MAX_SPEED, ball.speed * 1.045);
    ball.vx = Math.cos(angle) * ball.speed * direction;
    ball.vy = Math.sin(angle) * ball.speed;
    ball.x = isPlayer ? paddleX + PADDLE_W + 0.5 : paddleX - BALL_SIZE - 0.5;

    if (!isPlayer) {
      state.botNoise = (Math.random() - 0.5) * 70;
    }
  }

  function updatePlayer(dt) {
    const up = state.keys.has("ArrowUp") || state.keys.has("KeyW");
    const down = state.keys.has("ArrowDown") || state.keys.has("KeyS");
    if (up !== down) {
      state.playerTargetY = state.playerY;
      state.playerY += (up ? -1 : 1) * PLAYER_SPEED * dt;
    } else {
      const diff = state.playerTargetY - state.playerY;
      const maxStep = PLAYER_SPEED * dt;
      state.playerY += clamp(diff, -maxStep, maxStep);
    }
    state.playerY = clamp(state.playerY, 16, H - PADDLE_H - 16);
    state.playerTargetY = clamp(state.playerTargetY, 16, H - PADDLE_H - 16);
  }

  function updateBot(dt) {
    const ball = state.ball;
    let targetY = H / 2 - PADDLE_H / 2;

    if (ball.vx > 0) {
      const ballCenterY = ball.y + BALL_SIZE / 2;
      const travelTime = Math.max(0, (BOT_X - ball.x) / Math.max(ball.vx, 1));
      const projectedY = ballCenterY + ball.vy * travelTime;
      let reflected = projectedY;
      const top = 16 + BALL_SIZE / 2;
      const bottom = H - 16 - BALL_SIZE / 2;
      const span = bottom - top;
      if (span > 0) {
        const wrapped = ((((reflected - top) % (span * 2)) + span * 2) % (span * 2));
        reflected = top + (wrapped <= span ? wrapped : span * 2 - wrapped);
      }
      targetY = reflected - PADDLE_H / 2 + state.botNoise;
      // Add a small late-reaction wobble so the bot is beatable and lively.
      targetY += Math.sin(performance.now() / 430) * 12;
    }

    targetY = clamp(targetY, 16, H - PADDLE_H - 16);
    const diff = targetY - state.botY;
    const maxStep = BOT_SPEED * dt;
    state.botY += clamp(diff, -maxStep, maxStep);
  }

  function updateBall(dt) {
    const ball = state.ball;
    ball.x += ball.vx * dt;
    ball.y += ball.vy * dt;

    const top = 16;
    const bottom = H - 16;
    if (ball.y < top) {
      ball.y = top;
      ball.vy = Math.abs(ball.vy);
    } else if (ball.y + BALL_SIZE > bottom) {
      ball.y = bottom - BALL_SIZE;
      ball.vy = -Math.abs(ball.vy);
    }

    const playerX = PADDLE_X;
    const botX = BOT_X;
    const overlapsPlayerX = ball.x <= playerX + PADDLE_W && ball.x + BALL_SIZE >= playerX;
    const overlapsPlayerY = ball.y + BALL_SIZE >= state.playerY && ball.y <= state.playerY + PADDLE_H;
    if (ball.vx < 0 && overlapsPlayerX && overlapsPlayerY) {
      bounceOffPaddle(playerX, state.playerY, true);
    }

    const overlapsBotX = ball.x + BALL_SIZE >= botX && ball.x <= botX + PADDLE_W;
    const overlapsBotY = ball.y + BALL_SIZE >= state.botY && ball.y <= state.botY + PADDLE_H;
    if (ball.vx > 0 && overlapsBotX && overlapsBotY) {
      bounceOffPaddle(botX, state.botY, false);
    }

    if (ball.x + BALL_SIZE < 0) {
      botScored();
    } else if (ball.x > W) {
      playerScored();
    }
  }

  function update(dt) {
    if (state.phase === "serving") {
      state.serveTimer -= dt;
      updatePlayer(dt);
      updateBot(dt);
      if (state.serveTimer <= 0) {
        state.phase = "playing";
        setPhase("playing");
      }
      return;
    }
    if (state.phase !== "playing") {
      return;
    }
    updatePlayer(dt);
    updateBot(dt);
    updateBall(dt);
  }

  function roundedRect(context, x, y, width, height, radius) {
    const r = Math.min(radius, width / 2, height / 2);
    context.beginPath();
    context.moveTo(x + r, y);
    context.arcTo(x + width, y, x + width, y + height, r);
    context.arcTo(x + width, y + height, x, y + height, r);
    context.arcTo(x, y + height, x, y, r);
    context.arcTo(x, y, x + width, y, r);
    context.closePath();
  }

  function draw() {
    ctx.clearRect(0, 0, W, H);

    const bg = ctx.createLinearGradient(0, 0, W, H);
    bg.addColorStop(0, "#111536");
    bg.addColorStop(0.55, "#0b0f26");
    bg.addColorStop(1, "#080a18");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    // Soft court glow.
    const glow = ctx.createRadialGradient(W / 2, H / 2, 20, W / 2, H / 2, W * 0.62);
    glow.addColorStop(0, "rgba(131, 116, 255, 0.16)");
    glow.addColorStop(1, "rgba(131, 116, 255, 0)");
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, W, H);

    // Court boundary.
    ctx.strokeStyle = "rgba(174, 182, 216, 0.28)";
    ctx.lineWidth = 2;
    roundedRect(ctx, 16, 16, W - 32, H - 32, 18);
    ctx.stroke();

    // Center net.
    ctx.save();
    ctx.setLineDash([12, 14]);
    ctx.strokeStyle = "rgba(174, 182, 216, 0.32)";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(W / 2, 26);
    ctx.lineTo(W / 2, H - 26);
    ctx.stroke();
    ctx.restore();

    // Center circle.
    ctx.strokeStyle = "rgba(174, 182, 216, 0.16)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(W / 2, H / 2, 58, 0, Math.PI * 2);
    ctx.stroke();

    // Paddles with soft shadows.
    ctx.save();
    ctx.shadowBlur = 22;
    ctx.shadowColor = "rgba(255, 180, 84, 0.55)";
    ctx.fillStyle = "#ffb454";
    roundedRect(ctx, PADDLE_X, state.playerY, PADDLE_W, PADDLE_H, 7.5);
    ctx.fill();
    ctx.restore();

    ctx.save();
    ctx.shadowBlur = 22;
    ctx.shadowColor = "rgba(131, 116, 255, 0.65)";
    ctx.fillStyle = "#8374ff";
    roundedRect(ctx, BOT_X, state.botY, PADDLE_W, PADDLE_H, 7.5);
    ctx.fill();
    ctx.restore();

    // Ball.
    ctx.save();
    ctx.shadowBlur = 18;
    ctx.shadowColor = "rgba(248, 243, 233, 0.65)";
    ctx.fillStyle = "#f8f3e9";
    roundedRect(ctx, state.ball.x, state.ball.y, BALL_SIZE, BALL_SIZE, 4);
    ctx.fill();
    ctx.restore();

    // Serve indicator.
    if (state.phase === "serving") {
      ctx.save();
      ctx.fillStyle = "rgba(248, 243, 233, 0.72)";
      ctx.font = "600 15px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Serving…", W / 2, H / 2 + 92);
      ctx.restore();
    }
  }

  function frame(now) {
    const elapsed = Math.min((now - state.lastTime) / 1000, 0.05);
    state.lastTime = now;
    if (elapsed > 0) {
      update(elapsed);
    }
    draw();
    window.requestAnimationFrame(frame);
  }

  function pointerToCourtY(event) {
    const rect = canvas.getBoundingClientRect();
    const ratio = rect.height > 0 ? (event.clientY - rect.top) / rect.height : 0.5;
    return clamp(ratio * H, 0, H);
  }

  canvas.addEventListener("pointerdown", event => {
    if (state.phase === "idle" || state.phase === "over") {
      return;
    }
    canvas.setPointerCapture(event.pointerId);
    state.playerTargetY = pointerToCourtY(event) - PADDLE_H / 2;
  });

  canvas.addEventListener("pointermove", event => {
    if (state.phase === "idle" || state.phase === "over") {
      return;
    }
    // Mouse hover steers immediately; touch requires contact.
    if (event.pointerType === "mouse" || event.buttons > 0 || canvas.hasPointerCapture(event.pointerId)) {
      state.playerTargetY = pointerToCourtY(event) - PADDLE_H / 2;
    }
  });

  window.addEventListener("keydown", event => {
    if (event.code === "Space") {
      event.preventDefault();
      togglePause();
      return;
    }
    if (event.code === "KeyR") {
      event.preventDefault();
      restartMatch();
      return;
    }
    if (["ArrowUp", "ArrowDown", "KeyW", "KeyS"].includes(event.code)) {
      if (state.phase === "playing" || state.phase === "serving") {
        event.preventDefault();
        state.keys.add(event.code);
      }
    }
  });

  window.addEventListener("keyup", event => {
    state.keys.delete(event.code);
  });

  window.addEventListener("blur", () => {
    state.keys.clear();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden && (state.phase === "playing" || state.phase === "serving")) {
      state.phase = "paused";
      setPhase("paused");
    }
  });

  overlayButton.addEventListener("click", togglePause);
  pauseButton.addEventListener("click", togglePause);
  restartButton.addEventListener("click", restartMatch);

  updateScoreboard();
  setPhase("idle");
  draw();
  state.lastTime = performance.now();
  window.requestAnimationFrame(frame);
})();
