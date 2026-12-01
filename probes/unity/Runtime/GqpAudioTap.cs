// Records what the game plays, from INSIDE the engine, to a WAV: -gqp-audio "C:\path\run.wav".
// Why inside: QA runs are muted per-app (nobody wants a game shouting during a test), and a muted window records
// silence from the outside. OnAudioFilterRead on the AudioListener gets the final mix before the OS mixer, so the
// audio lens can measure loudness, clipping and silences of a muted run. Attach the file to the session with
// session_attach_video (or put it next to the video and pass it as the audio file).
using System;
using System.IO;
using System.Threading;
using UnityEngine;

namespace GameQA
{
    public sealed class GqpAudioTap : MonoBehaviour
    {
        static string path;
        FileStream file;
        int channels, rate;
        long samples;
        float nextLook;
        readonly object gate = new object();

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Boot()
        {
            var args = Environment.GetCommandLineArgs();
            int i = Array.IndexOf(args, "-gqp-audio");
            if (i < 0 || i + 1 >= args.Length) return;
            path = args[i + 1];
            var go = new GameObject("GqpAudioTap");
            DontDestroyOnLoad(go);
            go.AddComponent<GqpAudioTap>();
        }

        // The listener moves with the camera and is re-created by scene loads: follow it.
        void LateUpdate()
        {
            if (rate == 0) rate = AudioSettings.outputSampleRate;   // main thread only; Write runs on the audio thread
            if (Time.unscaledTime < nextLook) return;               // a scene search every frame would cost the fps we measure
            nextLook = Time.unscaledTime + 1f;
            var l = FindFirstObjectByType<AudioListener>();
            if (l == null || l.GetComponent<Tap>() != null) return;
            l.gameObject.AddComponent<Tap>().owner = this;
        }

        internal void Write(float[] data, int ch)
        {
            lock (gate)
            {
                if (rate == 0) return;
                if (file == null)
                {
                    channels = ch;
                    Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path)));
                    file = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.Read);
                    file.Write(new byte[44], 0, 44);        // header written on close, when the length is known
                }
                if (ch != channels) return;                  // a listener with another layout: skip, never mix shapes
                var buf = new byte[data.Length * 2];
                for (int k = 0; k < data.Length; k++)
                {
                    short s = (short)Mathf.Clamp(Mathf.RoundToInt(data[k] * 32767f), -32768, 32767);
                    buf[2 * k] = (byte)s;
                    buf[2 * k + 1] = (byte)(s >> 8);
                }
                file.Write(buf, 0, buf.Length);
                samples += data.Length;
                if (samples % (rate * channels * 10) < data.Length) file.Flush();   // a crash keeps most of the run
            }
        }

        void OnApplicationQuit() => Close();
        void OnDestroy() => Close();

        void Close()
        {
            lock (gate)
            {
                if (file == null) return;
                long bytes = samples * 2;
                file.Seek(0, SeekOrigin.Begin);
                var w = new BinaryWriter(file);
                w.Write("RIFF".ToCharArray()); w.Write((int)(36 + bytes)); w.Write("WAVE".ToCharArray());
                w.Write("fmt ".ToCharArray()); w.Write(16); w.Write((short)1); w.Write((short)channels);
                w.Write(rate); w.Write(rate * channels * 2); w.Write((short)(channels * 2)); w.Write((short)16);
                w.Write("data".ToCharArray()); w.Write((int)bytes);
                w.Flush();
                file.Dispose();
                file = null;
            }
        }

        sealed class Tap : MonoBehaviour
        {
            internal GqpAudioTap owner;
            void OnAudioFilterRead(float[] data, int ch) { if (owner != null) owner.Write(data, ch); }
        }
    }
}
