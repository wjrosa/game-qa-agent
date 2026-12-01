// Game QA Protocol (GQP v0) probe for Unity. First run in a real build (Bernadette, Unity 6000.4, Mono) on 1 Dec 2026.
//
// Starts only when the player was launched with -gqp (or env GQP=1), so it can ship in a build and stay inert.
// Port: -gqp-port N or env GQP_PORT (default 47800). Endpoint: ws://127.0.0.1:47800/gqp (any path)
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
using System.Net.Sockets;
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
        TcpListener listener;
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
            public TcpClient Tcp;
            public NetworkStream Stream;
            public readonly ConcurrentQueue<(int, byte[])> Control = new ConcurrentQueue<(int, byte[])>();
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

        // A minimal RFC 6455 server on a plain TcpListener. Unity's Mono HttpListener answers every upgrade with
        // IsWebSocketRequest == false (found on the first real build, 1 Dec 2026), and IL2CPP has no http.sys either;
        // raw sockets work on every Unity backend. Loopback only: the probe is a test door, not a network service.
        TcpListener StartListener()
        {
            try
            {
                var l = new TcpListener(IPAddress.Loopback, port);
                l.Start();
                return l;
            }
            catch (Exception e) { Debug.LogWarning($"[GQP] could not listen on 127.0.0.1:{port}: {e.Message}"); return null; }
        }

        async Task AcceptLoop(CancellationToken ct)
        {
            while (!ct.IsCancellationRequested)
            {
                TcpClient tcp;
                try { tcp = await listener.AcceptTcpClientAsync(); }
                catch { return; }   // listener stopped
                _ = Task.Run(async () =>
                {
                    try
                    {
                        tcp.NoDelay = true;
                        var stream = tcp.GetStream();
                        if (!await Handshake(stream)) { tcp.Close(); return; }
                        var client = new Client { Tcp = tcp, Stream = stream };
                        lock (clients) clients.Add(client);
                        _ = Task.Run(() => SendLoop(client, ct));
                        await ReceiveLoop(client, ct);
                    }
                    catch (Exception e) { Debug.LogWarning("[GQP] websocket accept failed: " + e.Message); try { tcp.Close(); } catch { } }
                });
            }
        }

        static async Task<bool> Handshake(NetworkStream s)
        {
            var head = new StringBuilder();
            var one = new byte[1];
            while (!head.ToString().EndsWith("\r\n\r\n"))
            {
                if (await s.ReadAsync(one, 0, 1) != 1 || head.Length > 16384) return false;
                head.Append((char)one[0]);
            }
            string key = null;
            foreach (var line in head.ToString().Split(new[] { "\r\n" }, StringSplitOptions.RemoveEmptyEntries))
            {
                int colon = line.IndexOf(':');
                if (colon > 0 && line.Substring(0, colon).Trim().Equals("Sec-WebSocket-Key", StringComparison.OrdinalIgnoreCase))
                    key = line.Substring(colon + 1).Trim();
            }
            if (key == null)
            {
                var no = Encoding.ASCII.GetBytes("HTTP/1.1 426 Upgrade Required\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                await s.WriteAsync(no, 0, no.Length);
                return false;
            }
            string accept;
            using (var sha = System.Security.Cryptography.SHA1.Create())
                accept = Convert.ToBase64String(sha.ComputeHash(Encoding.ASCII.GetBytes(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")));
            var ok = Encoding.ASCII.GetBytes("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
                                             "Sec-WebSocket-Accept: " + accept + "\r\n\r\n");
            await s.WriteAsync(ok, 0, ok.Length);
            return true;
        }

        static async Task<bool> ReadExactly(NetworkStream s, byte[] buf, int count)
        {
            int got = 0;
            while (got < count)
            {
                int n = await s.ReadAsync(buf, got, count - got);
                if (n <= 0) return false;
                got += n;
            }
            return true;
        }

        async Task ReceiveLoop(Client c, CancellationToken ct)
        {
            var hdr = new byte[14];
            var msg = new List<byte>();
            try
            {
                while (!ct.IsCancellationRequested)
                {
                    if (!await ReadExactly(c.Stream, hdr, 2)) break;
                    bool fin = (hdr[0] & 0x80) != 0;
                    int opcode = hdr[0] & 0x0F;
                    bool masked = (hdr[1] & 0x80) != 0;
                    long len = hdr[1] & 0x7F;
                    if (len == 126) { if (!await ReadExactly(c.Stream, hdr, 2)) break; len = (hdr[0] << 8) | hdr[1]; }
                    else if (len == 127)
                    {
                        if (!await ReadExactly(c.Stream, hdr, 8)) break;
                        len = 0; for (int k = 0; k < 8; k++) len = (len << 8) | hdr[k];
                    }
                    if (len > 64 * 1024 * 1024) break;           // a request is a few hundred bytes; this is garbage
                    var mask = new byte[4];
                    if (masked && !await ReadExactly(c.Stream, mask, 4)) break;
                    var payload = new byte[len];
                    if (len > 0 && !await ReadExactly(c.Stream, payload, (int)len)) break;
                    if (masked) for (int k = 0; k < payload.Length; k++) payload[k] ^= mask[k & 3];
                    if (opcode == 8) break;                                   // close
                    if (opcode == 9) { c.Control.Enqueue((10, payload)); c.Outbox.TryAdd(null); continue; }   // ping -> pong
                    if (opcode == 10) continue;                               // pong
                    msg.AddRange(payload);
                    if (!fin) continue;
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

        static async Task WriteFrame(NetworkStream s, int opcode, byte[] data)
        {
            var head = new List<byte> { (byte)(0x80 | opcode) };
            if (data.Length < 126) head.Add((byte)data.Length);
            else if (data.Length <= 0xFFFF) { head.Add(126); head.Add((byte)(data.Length >> 8)); head.Add((byte)data.Length); }
            else { head.Add(127); for (int k = 7; k >= 0; k--) head.Add((byte)((long)data.Length >> (8 * k))); }
            var h = head.ToArray();
            await s.WriteAsync(h, 0, h.Length);
            await s.WriteAsync(data, 0, data.Length);
        }

        async Task SendLoop(Client c, CancellationToken ct)
        {
            try
            {
                foreach (var text in c.Outbox.GetConsumingEnumerable(ct))
                {
                    while (c.Control.TryDequeue(out var ctl)) await WriteFrame(c.Stream, ctl.Item1, ctl.Item2);
                    if (text != null) await WriteFrame(c.Stream, 1, Encoding.UTF8.GetBytes(text));
                }
            }
            catch { Drop(c); }
        }

        void Drop(Client c)
        {
            lock (clients) clients.Remove(c);
            c.Outbox.CompleteAdding();
            try { c.Tcp?.Close(); } catch { }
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

        // A hook that throws must not kill the reply: the agent would wait forever. Nested coroutines (an action that
        // yields another, e.g. choose -> press) are stepped here too: Unity would run a yielded IEnumerator as its own
        // coroutine, outside this try, and its exception would again lose the reply (first real build, 1 Dec 2026).
        static IEnumerator RunSafely(IEnumerator inner, GqpActResult r)
        {
            var stack = new Stack<IEnumerator>();
            stack.Push(inner);
            while (stack.Count > 0)
            {
                object current;
                try
                {
                    if (!stack.Peek().MoveNext()) { stack.Pop(); continue; }
                    current = stack.Peek().Current;
                }
                catch (Exception e)
                {
                    r.Accepted = false;
                    r.Reason = "hook threw " + e.GetType().Name + ": " + e.Message;
                    Debug.LogWarning("[GQP] " + r.Reason + " | " + e.StackTrace);
                    yield break;
                }
                if (current is IEnumerator nested) { stack.Push(nested); continue; }
                yield return current;
            }
        }

        // End of frame so the picture is the finished frame with UI. In -batchmode -nographics there is no frame
        // and this never completes; run QA builds with graphics.
        IEnumerator Screenshot(Client c, object id, int maxWidth)
        {
            // A game that renders into its own target (an in-game recorder, a render scale) must step aside first, or
            // the capture fails (Bernadette's video recorder, 1 Dec 2026). Any failure is an error reply, never silence.
            int wait = 0;
            try { wait = hooks.BeforeScreenshot(); } catch (Exception e) { Debug.LogWarning("[GQP] BeforeScreenshot: " + e.Message); }
            for (int k = 0; k < wait; k++) yield return null;
            yield return new WaitForEndOfFrame();
            Texture2D shot = null;
            try { shot = ScreenCapture.CaptureScreenshotAsTexture(); } catch (Exception e) { Debug.LogWarning("[GQP] capture: " + e.Message); }
            if (shot == null || shot.width < 2)
            {
                Reply(c, id, null, "internal", "screen capture failed (the game renders into another target; implement BeforeScreenshot)");
                yield break;
            }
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
