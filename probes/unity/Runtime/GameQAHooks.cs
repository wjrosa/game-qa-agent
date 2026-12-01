// What the GAME supplies to the probe. Subclass GameQAHooks, override what your game can answer, and register it:
//
//     GameQAProbe.SetHooks(new MyGameHooks());
//
// Every override adds a capability to `hello` (found by reflection), so the agent never calls something the game
// did not implement. Anything left alone answers "unsupported".
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using UnityEngine;

namespace GameQA
{
    /// <summary>Filled by an action coroutine; sent back as the `act` reply when the coroutine ends.</summary>
    public class GqpActResult
    {
        /// <summary>False = this hook does not handle that action kind; the probe answers "unsupported".</summary>
        public bool Handled = true;
        public bool Accepted = true;
        public string Reason;
        /// <summary>Set when the action did not go through the real input path ("teleport", "direct_call"):
        /// the session then marks that stretch as not played.</summary>
        public string Shortcut;
        public Dictionary<string, object> Extra;
    }

    public abstract class GameQAHooks
    {
        /// <summary>Add what a player could know (player, entities, interactables, objectives, dialogue, ui,
        /// inventory, flags, beat; see docs/PROTOCOL.md "State"). The probe already set t, frame, scene, paused
        /// and input_mode; overwrite them if the game knows better (e.g. input_mode "menu").</summary>
        public virtual void FillState(Dictionary<string, object> state, float radius) { }

        /// <summary>Run one action through the game's REAL input path and yield until it has finished.
        /// The probe handles `wait` itself. For `press`/`move` with the Input System, queue device state, e.g.
        /// <c>InputSystem.QueueStateEvent(Keyboard.current, new KeyboardState(Key.Space))</c>, then release it;
        /// never call the function behind the button (a dead button must stay dead under test).</summary>
        public virtual IEnumerator Act(Dictionary<string, object> action, GqpActResult result)
        {
            result.Handled = false;
            yield break;
        }

        /// <summary>Return {"ok": bool, "detail": ...}. Names the agent knows: god, teleport, give, set_flag,
        /// time_scale, kill, skip_beat, seed.</summary>
        public virtual Dictionary<string, object> Cheat(string name, Dictionary<string, object> args) => null;

        /// <summary>Every player-visible string the game ships: {key, text, locale, context}.</summary>
        public virtual List<Dictionary<string, object>> DumpText() => null;

        /// <summary>{"screen": name, "widgets": [UiWidget]} for what is on screen now.</summary>
        public virtual Dictionary<string, object> DumpUi() => null;

        /// <summary>Start points: {id, name, beat}.</summary>
        public virtual List<Dictionary<string, object>> Checkpoints() => null;

        /// <summary>Load a checkpoint and yield until the game is playable again.</summary>
        public virtual IEnumerator Load(string checkpoint, GqpActResult result)
        {
            result.Handled = false;
            yield break;
        }

        /// <summary>Action kinds Act() handles, e.g. "press", "move", "goto", "interact". Listed in `hello`.</summary>
        public virtual IEnumerable<string> ActionKinds => new string[0];

        /// <summary>Called before a screenshot; return how many frames to wait first. Games that render into their own
        /// target (an in-game video recorder, a render-scale pass) step aside here, or the capture fails.</summary>
        public virtual int BeforeScreenshot() => 0;

        internal List<string> Capabilities()
        {
            var caps = new List<string> { "act:wait", "event:frame_stats", "event:log", "event:scene_changed" };
            foreach (var kind in ActionKinds) caps.Add("act:" + kind);
            void If(string method, string cap)
            {
                var m = GetType().GetMethod(method, BindingFlags.Public | BindingFlags.Instance);
                if (m != null && m.DeclaringType != typeof(GameQAHooks)) caps.Add(cap);
            }
            If(nameof(Cheat), "cheat");
            If(nameof(DumpText), "dump_text");
            If(nameof(DumpUi), "dump_ui");
            If(nameof(Checkpoints), "checkpoints");
            If(nameof(Load), "load");
            return caps;
        }

        /// <summary>Helper for positions: PROTOCOL.md wants [x, y, z] arrays.</summary>
        public static double[] V(Vector3 v) => new double[] { v.x, v.y, v.z };
    }

    /// <summary>Used until the game registers its own hooks: the agent still gets scene, frame stats, logs and
    /// screenshots, which is enough for the visual, performance and stability lenses.</summary>
    internal sealed class NoHooks : GameQAHooks { }
}
