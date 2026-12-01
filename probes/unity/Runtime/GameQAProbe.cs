// Game QA Protocol (GQP v0) probe for Unity. DRAFT: written against the protocol, not yet compiled in a project.
//
// Starts only when the player was launched with -gqp (or env GQP=1), so it can ship in a build and stay inert.
// Port: -gqp-port N or env GQP_PORT (default 47800). Endpoint: ws://localhost:47800/gqp/
//
// Threads: sockets run on background tasks; every request is queued and handled on the main thread in Update(),
// because Unity's API is main-thread only. Replies and events go out through one ordered send queue per client.
using System;
using System.Collections;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Net;
using System.Net.WebSockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.SceneManagement;
using Debug = UnityEngine.Debug;
using Obj = System.Collections.Generic.Dictionary<string, object>;

namespace GameQA
{
    public sealed class GameQAProbe : MonoBehaviour
    {
        public const string Protocol = "gqp/0";

        static GameQAProbe instance;
        static GameQAHooks hooks = new NoHooks();

        /// <summary>True when the probe is running (the game was started with -gqp).</summary>
        public static bool Enabled => instance != null;

        /// <summary>Register the game's hooks; may be called before or after the probe starts.</summary>
        public static void SetHooks(GameQAHooks h) => hooks = h ?? new NoHooks();

        /// <summary>Push an event (damage, death, objective, dialogue, text_shown, sound, music, item, beat_changed,
        /// anim, custom...). Safe from any thread; a no-op when the probe is off.</summary>
        public static void Emit(string ev, Obj data)
        {
            if (instance == null) return;
            instance.Broadcast(new Obj { ["event"] = ev, ["t"] = instance.Now, ["frame"] = instance.frame, ["data"] = data ?? new Obj() });
        }

        /// <summary>Extension point for the input lens: call from the game's input handling when a control was
        /// pressed, with consumed = whether anything reacted. consumed=false on a button is a dead button.</summary>
        public static void ReportInput(string control, bool consumed) =>
            Emit("input", new Obj { ["control"] = control, ["consumed"] = consumed });

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Boot()
        {
            if (!Requested(out int port)) return;
            var go = new GameObject("GameQAProbe");
            DontDestroyOnLoad(go);
            go.hideFlags = HideFlags.HideInHierarchy;
            go.AddComponent<GameQAProbe>().port = port;
        }

        static bool Requested(out int port)
        {
            var args = Environment.GetCommandLineArgs();
            port = 47800;
            int i = Array.FindIndex(args, a => a == "-gqp-port" || a == "--gqp-port");
            if (i >= 0 && i + 1 < args.Length) int.TryParse(args[i + 1], out port);
            else if (int.TryParse(Environment.GetEnvironmentVariable("GQP_PORT"), out int envPort)) port = envPort;
            return args.Any(a => a == "-gqp" || a == "--gqp") || Environment.GetEnvironmentVariable("GQP") == "1";
        }

        // ---- state -------------------------------------------------------------------------------------------
        int port;
        HttpListener listener;
        CancellationTokenSource cts;
        readonly Stopwatch clock = Stopwatch.StartNew();
        volatile int frame;
        readonly ConcurrentQueue<(Client client, Obj request)> inbox = new ConcurrentQueue<(Client, Obj)>();
        readonly List<Client> clients = new List<Client>();
        readonly List<float> frameMs = new List<float>(256);
        float statsWindowStart;

        double Now => Math.Round(clock.Elapsed.TotalSeconds, 3);

        sealed class Client
        {
            public WebSocket Socket;
            public readonly BlockingCollection<string> Outbox = new BlockingCollection<string>(4096);
        }

        void Start()
        {
            cts = new CancellationTokenSource();
            listener = StartListener();
            if (listener == null) { Destroy(gameObject); return; }
            instance = this;
            Application.logMessageReceivedThreaded += OnLog;
            SceneManager.activeSceneChanged += OnSceneChanged;
            Task.Run(() => AcceptLoop(cts.Token));
            Debug.Log($"[GQP] probe listening on ws://localhost:{port}/gqp/");
        }

        // http.sys (Windows .NET) needs a URL reservation for 127.0.0.1 without admin; "localhost" never does.
        // Unity's Mono listener accepts both. Try both, fall back to localhost only.
        HttpListener StartListener()
        {
            foreach (var hosts in new[] { new[] { "localhost", "127.0.0.1" }, new[] { "localhost" } })
            {
                var l = new HttpListener();
                foreach (var h in hosts) l.Prefixes.Add($"http://{h}:{port}/gqp/");
                try { l.Start(); return l; }
                catch (Exception e) { Debug.LogWarning($"[GQP] could not listen on {string.Join(",", hosts)}:{port}: {e.Message}"); l.Close(); }
            }
            return null;
        }

        async Task AcceptLoop(CancellationToken ct)
        {
            while (!ct.IsCancellationRequested)
            {
                HttpListenerContext ctx;
                try { ctx = await listener.GetContextAsync(); }
                catch { return; }   // listener stopped
                if (!ctx.Request.IsWebSocketRequest) { ctx.Response.StatusCode = 426; ctx.Response.Close(); continue; }
                try
                {
                    var wsCtx = await ctx.AcceptWebSocketAsync(null);
                    var client = new Client { Socket = wsCtx.WebSocket };
                    lock (clients) clients.Add(client);
                    _ = Task.Run(() => SendLoop(client, ct));
                    _ = Task.Run(() => ReceiveLoop(client, ct));
                }
                catch (Exception e) { Debug.LogWarning("[GQP] websocket accept failed: " + e.Message); }
            }
        }

        async Task ReceiveLoop(Client c, CancellationToken ct)
        {
            var buf = new byte[64 * 1024];
            var msg = new List<byte>();
            try
            {
                while (c.Socket.State == WebSocketState.Open && !ct.IsCancellationRequested)
                {
                    var r = await c.Socket.ReceiveAsync(new ArraySegment<byte>(buf), ct);
                    if (r.MessageType == WebSocketMessageType.Close) break;
                    msg.AddRange(new ArraySegment<byte>(buf, 0, r.Count));
                    if (!r.EndOfMessage) continue;
                    string text = Encoding.UTF8.GetString(msg.ToArray());
                    msg.Clear();
                    try
                    {
                        if (GqpJson.Parse(text) is Obj req) inbox.Enqueue((c, req));
                    }
                    catch (Exception e) { Reply(c, null, null, "bad_params", "invalid JSON: " + e.Message); }
                }
            }
            catch { /* the client went away */ }
            finally { Drop(c); }
        }

        async Task SendLoop(Client c, CancellationToken ct)
        {
            try
            {
                foreach (var text in c.Outbox.GetConsumingEnumerable(ct))
                {
                    var bytes = Encoding.UTF8.GetBytes(text);
                    await c.Socket.SendAsync(new ArraySegment<byte>(bytes), WebSocketMessageType.Text, true, ct);
                }
            }
            catch { Drop(c); }
        }

        void Drop(Client c)
        {
            lock (clients) clients.Remove(c);
            c.Outbox.CompleteAdding();
        }

        void Send(Client c, Obj msg)
        {
            if (c.Outbox.IsAddingCompleted) return;
            try { c.Outbox.TryAdd(GqpJson.Write(msg)); } catch (InvalidOperationException) { }
        }

        void Broadcast(Obj msg)
        {
            string text = GqpJson.Write(msg);
            lock (clients)
                foreach (var c in clients)
                    if (!c.Outbox.IsAddingCompleted) { try { c.Outbox.TryAdd(text); } catch (InvalidOperationException) { } }
        }

        void Reply(Client c, object id, object result, string errCode = null, string errMessage = null)
        {
            var msg = new Obj { ["id"] = id };
            if (errCode != null) msg["error"] = new Obj { ["code"] = errCode, ["message"] = errMessage };
            else msg["result"] = result;
            Send(c, msg);
        }

        // ---- main thread ---------------------------------------------------------------------------------------
        void Update()
        {
            frame = Time.frameCount;
            CollectFrameStats();
            while (inbox.TryDequeue(out var item)) Handle(item.client, item.request);
        }

        void Handle(Client c, Obj req)
        {
            req.TryGetValue("id", out object id);
            string method = req.TryGetValue("method", out object m) ? m as string : null;
            var p = req.TryGetValue("params", out object po) && po is Obj pd ? pd : new Obj();
            try
            {
                switch (method)
                {
                    case "hello":
                        Reply(c, id, new Obj
                        {
                            ["game"] = Application.productName, ["build"] = Application.version,
                            ["engine"] = "unity " + Application.unityVersion, ["protocol"] = Protocol,
                            ["capabilities"] = hooks.Capabilities(),
                        });
                        break;
                    case "state": Reply(c, id, State(Num(p, "radius", 30))); break;
                    case "act": StartCoroutine(Act(c, id, p)); break;
                    case "cheat":
                        var res = hooks.Cheat(p.TryGetValue("name", out var n) ? n as string : null,
                                              p.TryGetValue("args", out var a) && a is Obj ad ? ad : new Obj());
                        if (res == null) Reply(c, id, null, "unsupported", "the game supplied no cheat hook");
                        else Reply(c, id, res);
                        break;
                    case "screenshot": StartCoroutine(Screenshot(c, id, (int)Num(p, "max_width", 0))); break;
                    case "dump_text": Optional(c, id, hooks.DumpText(), "strings"); break;
                    case "dump_ui":
                        var ui = hooks.DumpUi();
                        if (ui == null) Reply(c, id, null, "unsupported", "the game supplied no DumpUi hook");
                        else Reply(c, id, ui);
                        break;
                    case "checkpoints": Optional(c, id, hooks.Checkpoints(), "items"); break;
                    case "load": StartCoroutine(Load(c, id, p.TryGetValue("checkpoint", out var cp) ? cp as string : null)); break;
                    case "quit": Reply(c, id, new Obj { ["ok"] = true }); Application.Quit(); break;
                    default: Reply(c, id, null, "unknown_method", $"no method '{method}'"); break;
                }
            }
            catch (Exception e) { Reply(c, id, null, "internal", e.GetType().Name + ": " + e.Message); }
        }

        void Optional<T>(Client c, object id, List<T> list, string field)
        {
            if (list == null) Reply(c, id, null, "unsupported", "the game supplied no hook for this method");
            else Reply(c, id, new Obj { [field] = list });
        }

        Obj State(float radius)
        {
            var s = new Obj
            {
                ["t"] = Now, ["frame"] = Time.frameCount, ["scene"] = SceneManager.GetActiveScene().name,
                ["paused"] = Time.timeScale == 0f, ["input_mode"] = "gameplay",
            };
            hooks.FillState(s, radius);
            s["t"] = Now;
            s["frame"] = Time.frameCount;
            return s;
        }

        IEnumerator Act(Client c, object id, Obj action)
        {
            float started = Time.realtimeSinceStartup;
            var r = new GqpActResult();
            string kind = action.TryGetValue("kind", out var k) ? k as string : null;
            if (kind == "wait")
                yield return new WaitForSecondsRealtime(Num(action, "seconds", 1));
            else
                yield return RunSafely(hooks.Act(action, r), r);
            if (!r.Handled) { r.Accepted = false; r.Reason = $"the game's Act hook does not handle '{kind}'"; }
            var reply = new Obj { ["accepted"] = r.Accepted, ["elapsed_s"] = Math.Round(Time.realtimeSinceStartup - started, 3) };
            if (r.Reason != null) reply["reason"] = r.Reason;
            if (r.Shortcut != null) reply["shortcut"] = r.Shortcut;
            if (r.Extra != null) foreach (var kv in r.Extra) reply[kv.Key] = kv.Value;
            Reply(c, id, reply);
        }

        IEnumerator Load(Client c, object id, string checkpoint)
        {
            var r = new GqpActResult();
            yield return RunSafely(hooks.Load(checkpoint, r), r);
            if (!r.Handled) Reply(c, id, null, "unsupported", "the game supplied no Load hook");
            else Reply(c, id, new Obj { ["ok"] = r.Accepted, ["detail"] = r.Reason });
        }

        // A hook that throws must not kill the reply: the agent would wait forever.
        static IEnumerator RunSafely(IEnumerator inner, GqpActResult r)
        {
            while (true)
            {
                object current;
                try
                {
                    if (!inner.MoveNext()) yield break;
                    current = inner.Current;
                }
                catch (Exception e)
                {
                    r.Accepted = false;
                    r.Reason = "hook threw " + e.GetType().Name + ": " + e.Message;
                    yield break;
                }
                yield return current;
            }
        }

        // End of frame so the picture is the finished frame with UI. In -batchmode -nographics there is no frame
        // and this never completes; run QA builds with graphics.
        IEnumerator Screenshot(Client c, object id, int maxWidth)
        {
            yield return new WaitForEndOfFrame();
            Texture2D shot = ScreenCapture.CaptureScreenshotAsTexture();
            Texture2D outTex = shot;
            if (maxWidth > 0 && shot.width > maxWidth)
            {
                int h = Mathf.RoundToInt(shot.height * (float)maxWidth / shot.width);
                var rt = RenderTexture.GetTemporary(maxWidth, h);
                Graphics.Blit(shot, rt);
                var prev = RenderTexture.active;
                RenderTexture.active = rt;
                outTex = new Texture2D(maxWidth, h, TextureFormat.RGB24, false);
                outTex.ReadPixels(new Rect(0, 0, maxWidth, h), 0, 0);
                outTex.Apply();
                RenderTexture.active = prev;
                RenderTexture.ReleaseTemporary(rt);
            }
            byte[] png = outTex.EncodeToPNG();
            Reply(c, id, new Obj { ["png_base64"] = Convert.ToBase64String(png), ["width"] = outTex.width, ["height"] = outTex.height });
            if (outTex != shot) Destroy(outTex);
            Destroy(shot);
        }

        // Unscaled deltas: a slow-motion cheat must not read as a frame-rate drop.
        void CollectFrameStats()
        {
            frameMs.Add(Time.unscaledDeltaTime * 1000f);
            float now = Time.realtimeSinceStartup;
            if (now - statsWindowStart < 1f) return;
            var sorted = frameMs.OrderBy(x => x).ToList();
            float Pick(float q) => sorted[Mathf.Min(sorted.Count - 1, (int)(q * sorted.Count))];
            Emit("frame_stats", new Obj
            {
                ["fps"] = Math.Round(frameMs.Count / (now - statsWindowStart), 1),
                ["frame_ms_p50"] = Pick(0.5f), ["frame_ms_p99"] = Pick(0.99f), ["frame_ms_max"] = sorted[sorted.Count - 1],
                ["mem_mb"] = Math.Round(UnityEngine.Profiling.Profiler.GetTotalAllocatedMemoryLong() / 1048576.0, 1),
            });
            frameMs.Clear();
            statsWindowStart = now;
        }

        // Any thread. Our own [GQP] lines are skipped so a send failure cannot feed itself.
        void OnLog(string message, string stack, LogType type)
        {
            if (message.StartsWith("[GQP]")) return;
            string level = type == LogType.Exception ? "exception"
                : type == LogType.Error || type == LogType.Assert ? "error"
                : type == LogType.Warning ? "warning" : null;
            if (level == null) return;
            Emit("log", new Obj { ["level"] = level, ["message"] = message, ["stack"] = stack });
        }

        // Unity does not time the load for us; load_s stays null unless the game emits its own scene_changed.
        void OnSceneChanged(Scene from, Scene to) =>
            Emit("scene_changed", new Obj { ["from"] = from.name, ["to"] = to.name, ["load_s"] = null });

        static float Num(Obj p, string key, float fallback) =>
            p.TryGetValue(key, out var v) && v is double d ? (float)d : fallback;

        void OnDestroy()
        {
            if (instance != this) return;
            instance = null;
            Application.logMessageReceivedThreaded -= OnLog;
            SceneManager.activeSceneChanged -= OnSceneChanged;
            cts?.Cancel();
            try { listener?.Stop(); } catch { }
            lock (clients) foreach (var c in clients) c.Outbox.CompleteAdding();
        }
    }
}
