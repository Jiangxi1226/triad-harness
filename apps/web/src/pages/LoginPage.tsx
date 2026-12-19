import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Button, Form, Input } from "antd";
import { showApiError } from "../api/client";
import { BrandMark } from "../components/BrandMark";
import { useAuthStore } from "../stores/auth";

interface LoginForm {
  email: string;
  password: string;
}

const CODE_GLYPHS = "01{}[]()<>/\\=+-*&|:;.#%$ABCDEFabcdef";
const RAIN_COLORS = ["37, 99, 235", "14, 165, 233", "79, 70, 229", "8, 145, 178", "100, 116, 139"];
const RIPPLE_COLORS = ["56, 189, 248", "52, 211, 153", "129, 140, 248", "34, 211, 238"];
const AREA_RADIUS = 180;

export function LoginPage() {
  const [loading, setLoading] = useState(false);
  const stageRef = useRef<HTMLDivElement>(null);
  const rainRef = useRef<HTMLCanvasElement>(null);
  const trailRef = useRef<HTMLCanvasElement>(null);
  const pointerRef = useRef({ x: 0, y: 0, tx: 0, ty: 0, active: false });
  const rippleId = useRef(0);
  const [ripples, setRipples] = useState<{ id: number; x: number; y: number; color: string }[]>([]);
  const login = useAuthStore((state) => state.login);
  const status = useAuthStore((state) => state.status);
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? "/console";

  useEffect(() => {
    const stage = stageRef.current;
    const rainCanvas = rainRef.current;
    const trailCanvas = trailRef.current;
    if (!stage || !rainCanvas || !trailCanvas) return;
    const rainCtx = rainCanvas.getContext("2d");
    const trailCtx = trailCanvas.getContext("2d");
    if (!rainCtx || !trailCtx) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let raf = 0;
    let lastFrame = 0;

    interface TrailPoint {
      x: number;
      y: number;
      life: number;
      color: string;
      size: number;
    }
    let trail: TrailPoint[] = [];
    let trailColorIndex = 0;
    let lastSpawn = { x: 0, y: 0 };

    interface Drop {
      x: number;
      y: number;
      speed: number;
      color: string;
      length: number;
    }
    let drops: Drop[] = [];

    const resize = () => {
      const rect = stage.getBoundingClientRect();
      width = Math.max(1, rect.width);
      height = Math.max(1, rect.height);
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      for (const canvas of [rainCanvas, trailCanvas]) {
        canvas.width = Math.floor(width * dpr);
        canvas.height = Math.floor(height * dpr);
        canvas.style.width = `${width}px`;
        canvas.style.height = `${height}px`;
      }
      rainCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      trailCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const columnWidth = width < 720 ? 20 : 26;
      const columns = Math.max(14, Math.floor(width / columnWidth));
      drops = Array.from({ length: columns }, (_, index) => ({
        x: index * columnWidth + Math.random() * 8 + 6,
        y: Math.random() * height,
        speed: 20 + Math.random() * 38,
        color: RAIN_COLORS[index % RAIN_COLORS.length],
        length: 8 + Math.floor(Math.random() * 11),
      }));
    };

    const glyphAt = (x: number, y: number, tick: number) => {
      const seed = Math.floor(x * 0.37 + y * 0.61) + tick * 11;
      return CODE_GLYPHS[Math.abs(seed) % CODE_GLYPHS.length];
    };

    const drawRain = (now: number, dt: number) => {
      rainCtx.clearRect(0, 0, width, height);
      rainCtx.textAlign = "center";
      rainCtx.textBaseline = "middle";
      rainCtx.font = '600 14px "JetBrains Mono", "Cascadia Code", Consolas, monospace';
      const tick = Math.floor(now / 220);
      const pointer = pointerRef.current;
      const radiusSq = AREA_RADIUS * AREA_RADIUS;
      for (const drop of drops) {
        drop.y += drop.speed * dt;
        if (drop.y - drop.length * 17 > height) {
          drop.y = -Math.random() * height * 0.3;
          drop.x = Math.random() * width;
          drop.speed = 20 + Math.random() * 38;
          drop.length = 8 + Math.floor(Math.random() * 11);
          drop.color = RAIN_COLORS[Math.floor(Math.random() * RAIN_COLORS.length)];
        }
        for (let k = 0; k < drop.length; k += 1) {
          const cy = drop.y - k * 17;
          if (cy < -18 || cy > height + 18) continue;
          let alpha = k === 0 ? 0.58 : (1 - k / drop.length) * 0.26;
          if (pointer.active) {
            const dx = drop.x - pointer.x;
            const dy = cy - pointer.y;
            const distSq = dx * dx + dy * dy;
            if (distSq < radiusSq) {
              const boost = 1 - Math.sqrt(distSq) / AREA_RADIUS;
              alpha = Math.min(0.88, alpha + boost * 0.56);
            }
          }
          rainCtx.fillStyle = `rgba(${drop.color}, ${alpha.toFixed(3)})`;
          rainCtx.fillText(glyphAt(drop.x, cy, tick), drop.x, cy);
        }
      }
    };

    const drawTrail = (dt: number) => {
      trailCtx.clearRect(0, 0, width, height);
      const pointer = pointerRef.current;
      if (pointer.active) {
        const ease = Math.min(1, dt * 20);
        pointer.x += (pointer.tx - pointer.x) * ease;
        pointer.y += (pointer.ty - pointer.y) * ease;
        const dx = pointer.x - lastSpawn.x;
        const dy = pointer.y - lastSpawn.y;
        const dist = Math.hypot(dx, dy);
        if (dist > 1.5) {
          const steps = Math.min(6, Math.max(1, Math.floor(dist / 8)));
          for (let s = 1; s <= steps; s += 1) {
            const t = s / steps;
            trailColorIndex = (trailColorIndex + 1) % RAIN_COLORS.length;
            trail.push({
              x: lastSpawn.x + dx * t,
              y: lastSpawn.y + dy * t,
              life: 1,
              color: RAIN_COLORS[trailColorIndex],
              size: 2 + Math.random() * 2.4,
            });
          }
          lastSpawn = { x: pointer.x, y: pointer.y };
        }
      }
      for (const point of trail) point.life -= dt * 1.9;
      trail = trail.filter((point) => point.life > 0.02);
      if (trail.length === 0) return;

      trailCtx.globalCompositeOperation = "source-over";
      trailCtx.lineCap = "round";
      trailCtx.lineJoin = "round";

      // 轨迹连线：越靠近鼠标越亮越粗，尾部逐渐淡出
      for (let i = 1; i < trail.length; i += 1) {
        const a = trail[i - 1];
        const b = trail[i];
        const life = (a.life + b.life) / 2;
        trailCtx.beginPath();
        trailCtx.moveTo(a.x, a.y);
        trailCtx.lineTo(b.x, b.y);
        trailCtx.strokeStyle = `rgba(${b.color}, ${(life * 0.68).toFixed(3)})`;
        trailCtx.lineWidth = 0.8 + life * 4.6;
        trailCtx.shadowColor = `rgba(${b.color}, ${(life * 0.85).toFixed(3)})`;
        trailCtx.shadowBlur = 6 + life * 16;
        trailCtx.stroke();
      }

      // 轨迹粒子光点
      for (const point of trail) {
        const life = Math.max(0, point.life);
        trailCtx.beginPath();
        trailCtx.arc(point.x, point.y, point.size * (0.4 + life * 0.6), 0, Math.PI * 2);
        trailCtx.fillStyle = `rgba(${point.color}, ${(life * 0.82).toFixed(3)})`;
        trailCtx.shadowColor = `rgba(${point.color}, ${(life * 0.9).toFixed(3)})`;
        trailCtx.shadowBlur = 10 + life * 14;
        trailCtx.fill();
      }
      trailCtx.shadowBlur = 0;

      if (pointer.active) {
        trailCtx.beginPath();
        trailCtx.arc(pointer.x, pointer.y, 3.4, 0, Math.PI * 2);
        trailCtx.fillStyle = "rgba(255, 255, 255, 0.9)";
        trailCtx.shadowColor = "rgba(59, 130, 246, 0.9)";
        trailCtx.shadowBlur = 18;
        trailCtx.fill();
        trailCtx.shadowBlur = 0;
      }
    };

    const render = (now: number) => {
      raf = requestAnimationFrame(render);
      if (now - lastFrame < 33) return;
      const dt = Math.min(0.06, (now - (lastFrame || now)) / 1000);
      lastFrame = now;
      drawRain(now, dt);
      drawTrail(dt);
    };

    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(stage);
    window.addEventListener("resize", resize);
    if (!reducedMotion) {
      raf = requestAnimationFrame(render);
    } else {
      drawRain(0, 0);
    }

    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
      window.removeEventListener("resize", resize);
    };
  }, []);

  if (status === "ready") return <Navigate to="/console" replace />;

  const trackPointer = (event: ReactPointerEvent<HTMLDivElement>) => {
    const stage = stageRef.current;
    if (!stage) return;
    const rect = stage.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    stage.style.setProperty("--mx", `${x}px`);
    stage.style.setProperty("--my", `${y}px`);
    const pointer = pointerRef.current;
    if (!pointer.active) {
      pointer.x = x;
      pointer.y = y;
    }
    pointer.tx = x;
    pointer.ty = y;
    pointer.active = true;
  };

  const clearPointer = () => {
    pointerRef.current.active = false;
  };

  const spawnRipple = (event: ReactPointerEvent<HTMLDivElement>) => {
    const stage = stageRef.current;
    if (!stage) return;
    const rect = stage.getBoundingClientRect();
    const id = ++rippleId.current;
    const color = RIPPLE_COLORS[id % RIPPLE_COLORS.length];
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top + stage.scrollTop;
    setRipples((prev) => [...prev.slice(-7), { id, x, y, color }]);
    window.setTimeout(() => setRipples((prev) => prev.filter((item) => item.id !== id)), 760);
  };

  const submit = async (values: LoginForm) => {
    setLoading(true);
    try {
      await login(values.email.trim(), values.password);
      navigate(from, { replace: true });
    } catch (error) {
      showApiError(error);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-stage" ref={stageRef} onPointerMove={trackPointer} onPointerLeave={clearPointer} onPointerDown={spawnRipple}>
      <div className="login-aurora login-aurora-a" aria-hidden />
      <div className="login-aurora login-aurora-b" aria-hidden />
      <div className="login-aurora login-aurora-c" aria-hidden />
      <div className="login-grid" aria-hidden />
      <div className="login-beam" aria-hidden />
      <div className="login-spotlight" aria-hidden />
      <canvas className="login-rain" ref={rainRef} aria-hidden />
      <canvas className="login-trail" ref={trailRef} aria-hidden />
      <div className="login-ripples" aria-hidden>
        {ripples.map((ripple) => (
          <span
            key={ripple.id}
            className="login-ripple"
            style={{ left: ripple.x, top: ripple.y, borderColor: `rgba(${ripple.color}, 0.9)`, background: `rgba(${ripple.color}, 0.16)` }}
          />
        ))}
      </div>

      <div className="login-wrap">
        <section className="login-hero">
          <div className="login-orbit-system" aria-hidden>
            <span className="login-orbit-ring login-orbit-ring-1" />
            <span className="login-orbit-ring login-orbit-ring-2" />
            <span className="login-orbit-ring login-orbit-ring-3" />
          </div>
          <div className="login-logo">
            <div className="login-logo-core">
              <BrandMark size={52} />
            </div>
          </div>
          <h1 className="login-wordmark">TRIAD</h1>
        </section>

        <section className="login-panel">
          <div className="login-card">
            <div className="login-card-head">
              <h2>登录</h2>
            </div>
            <Form<LoginForm> layout="vertical" requiredMark={false} onFinish={(values) => void submit(values)} size="large">
              <Form.Item name="email" className="login-field" rules={[{ required: true, message: "请输入邮箱" }, { type: "email", message: "邮箱格式不正确" }]}>
                <Input autoComplete="username" placeholder="邮箱" prefix={<MailIcon />} />
              </Form.Item>
              <Form.Item name="password" className="login-field" rules={[{ required: true, message: "请输入密码" }]}>
                <Input.Password autoComplete="current-password" placeholder="密码" prefix={<LockIcon />} />
              </Form.Item>
              <Button className="login-submit" type="primary" htmlType="submit" block size="large" loading={loading}>
                <span>
                  {loading ? "正在进入" : "进入 Triad"}
                  <span className="login-arrow" aria-hidden>→</span>
                </span>
              </Button>
            </Form>
          </div>
        </section>
      </div>
    </div>
  );
}

function MailIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <rect x="3" y="5" width="18" height="14" rx="3" />
      <path d="m4 7 8 6 8-6" />
    </svg>
  );
}

function LockIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <rect x="4" y="10" width="16" height="10" rx="3" />
      <path d="M8 10V7a4 4 0 0 1 8 0v3" />
      <circle cx="12" cy="15" r="1.2" fill="currentColor" stroke="none" />
    </svg>
  );
}
