"""Radio dispatcher in a voice channel (like Hive Dispatch): /voice join · leave · say · status.

While connected, the dispatcher reads out new 911 calls, backup requests, priority traffic and /dispatch broadcast
with radio chirps. Speech uses edge-tts (free Microsoft voices, no key) and FFmpeg with a radio filter.
Needs:  discord.py[voice] (PyNaCl + davey for Discord's voice encryption), edge-tts, and ffmpeg on the host.
If ffmpeg or edge-tts is missing, the bot still joins and tells you what is missing (/voice status).
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import ASSETS, cfg

log = logging.getLogger(__name__)
SOUNDS = ASSETS / "sounds"
RADIO_FILTER = "highpass=f=280,lowpass=f=3300,acompressor=threshold=-20dB:ratio=4:attack=5:release=60,volume=1.7"

try:
    import edge_tts  # type: ignore
except ImportError:   # pragma: no cover - optional dependency
    edge_tts = None


def ffmpeg_path() -> Optional[str]:
    return os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg")


class Voice(commands.Cog):
    voice = app_commands.Group(name="voice", description="Radio dispatcher in a voice channel", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self.worker: Optional[asyncio.Task] = None
        self.counter = 0
        self.last_error: Optional[str] = None
        self.spoken = 0

    def cog_unload(self) -> None:
        if self.worker:
            self.worker.cancel()

    # ---------------------------------------------------------------- connection
    @property
    def vc(self) -> Optional[discord.VoiceClient]:
        g = self.bot.guild
        return g.voice_client if g and isinstance(g.voice_client, discord.VoiceClient) else None

    async def connect(self, channel: discord.VoiceChannel | discord.StageChannel) -> str:
        vc = self.vc
        if vc and vc.is_connected():
            if vc.channel.id != channel.id:
                await vc.move_to(channel)
        else:
            vc = await channel.connect(self_deaf=True, timeout=20, reconnect=True)
        await self.bot.db.set("voice:channel", channel.id)
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self.run_queue())
        return channel.mention

    async def disconnect(self) -> None:
        await self.bot.db.delete("voice:channel")
        vc = self.vc
        if vc:
            await vc.disconnect(force=True)

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        """Rejoin the radio channel after a restart."""
        cid = await self.bot.db.get("voice:channel")
        g = self.bot.guild
        if not cid or g is None or self.vc:
            return
        ch = g.get_channel(int(cid))
        if isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
            try:
                await self.connect(ch)
                log.info("Rejoined radio channel %s", ch.name)
            except Exception as e:   # noqa: BLE001 - voice failures must never stop the bot
                self.last_error = f"{e.__class__.__name__}: {e}"
                log.warning("Could not rejoin voice: %s", self.last_error)

    # ---------------------------------------------------------------- speaking
    async def speak(self, text: str, *, priority: bool = False) -> None:
        """Queue radio traffic. Priority traffic (10-99, emergencies) jumps the queue."""
        if not self.vc or not cfg("voice", "enabled", default=True):
            return
        self.counter += 1
        await self.queue.put((0 if priority else 1, self.counter, text[:600], priority))

    async def tts(self, text: str) -> Optional[str]:
        if edge_tts is None:
            self.last_error = "edge-tts is not installed (pip install edge-tts)"
            return None
        fd, path = tempfile.mkstemp(suffix=".mp3", prefix="csrp_radio_")
        os.close(fd)
        try:
            com = edge_tts.Communicate(text, cfg("voice", "tts_voice", default="en-US-GuyNeural"),
                                       rate=cfg("voice", "rate", default="+12%"))
            await asyncio.wait_for(com.save(path), 25)
            return path
        except Exception as e:   # noqa: BLE001
            self.last_error = f"TTS failed: {e.__class__.__name__}: {e}"
            log.warning(self.last_error)
            try:
                os.remove(path)
            except OSError:
                pass
            return None

    async def play(self, source: discord.AudioSource) -> None:
        vc = self.vc
        if not vc or not vc.is_connected():
            return
        done = asyncio.Event()
        loop = asyncio.get_running_loop()
        vc.play(source, after=lambda err: loop.call_soon_threadsafe(done.set))
        try:
            await asyncio.wait_for(done.wait(), 90)
        except asyncio.TimeoutError:
            vc.stop()

    def sound(self, name: str, ff: str) -> Optional[discord.AudioSource]:
        path = SOUNDS / name
        if not path.exists():
            return None
        return discord.FFmpegPCMAudio(str(path), executable=ff)

    async def run_queue(self) -> None:
        while True:
            _, _, text, priority = await self.queue.get()
            ff = ffmpeg_path()
            if not ff:
                self.last_error = "ffmpeg was not found on the host, so the dispatcher can't talk (set FFMPEG_PATH)"
                continue
            path = await self.tts(text)
            try:
                if priority and (s := self.sound("priority.wav", ff)):
                    await self.play(s)
                if s := self.sound("radio_in.wav", ff):
                    await self.play(s)
                if path:
                    await self.play(discord.FFmpegPCMAudio(path, executable=ff, options=f'-af "{RADIO_FILTER}"'))
                    self.spoken += 1
                if s := self.sound("radio_out.wav", ff):
                    await self.play(s)
            except Exception as e:   # noqa: BLE001
                self.last_error = f"Playback failed: {e.__class__.__name__}: {e}"
                log.warning(self.last_error)
            finally:
                if path:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            await asyncio.sleep(0.4)

    # ---------------------------------------------------------------- commands
    @voice.command(name="join", description="Bring the radio dispatcher into a voice channel")
    @app_commands.describe(channel="Voice channel (default: the one you're in)")
    @staff_only()
    async def join(self, interaction: discord.Interaction, channel: Optional[discord.VoiceChannel] = None):
        target = channel or (interaction.user.voice.channel if isinstance(interaction.user, discord.Member)
                             and interaction.user.voice else None)
        if target is None:
            return await ui.respond_text(interaction, "Pick a channel", "Join a voice channel first, or choose one in the command.", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            where = await self.connect(target)
        except RuntimeError as e:
            # discord.py raises RuntimeError when PyNaCl / davey aren't installed
            return await ui.respond_text(interaction, "Voice isn't installed",
                                         f"`{e}`\nInstall the voice extras: `pip install \"discord.py[voice]\"` (the host does this "
                                         "from requirements.txt on restart).", ok=False)
        except (discord.ClientException, asyncio.TimeoutError, discord.HTTPException) as e:
            return await ui.respond_text(interaction, "Couldn't join", f"`{e.__class__.__name__}: {e}`\n"
                                         "Check that I can **Connect** and **Speak** in that channel.", ok=False)
        problems = []
        if not ffmpeg_path():
            problems.append("ffmpeg isn't installed on the host, so I can join but not talk")
        if edge_tts is None:
            problems.append("edge-tts isn't installed (it's in requirements.txt: restart to install)")
        p = ui.card(f"{ui.e('radio')} Dispatcher on the radio", banner="voice", footer=True, ok=not problems)
        p.text(f"Connected to {where}. I'll read out new 911 calls, backup requests and priority traffic.\n"
               "Use `/voice say` to test it and `/voice leave` to disconnect.")
        if problems:
            p.text("⚠️ " + "\n⚠️ ".join(problems))
        await ui.respond(interaction, p)
        await self.speak(f"{cfg('dispatch', 'agency', default='California Dispatch')} is on the air. All units, radio check.")
        await self.bot.log_to("bot_logs", ui.card(f"{ui.e('radio')} Voice joined", lines=[f"**Channel:** {where}",
                                                                                          f"**By:** {interaction.user.mention}"]))

    @voice.command(name="leave", description="Disconnect the radio dispatcher")
    @staff_only()
    async def leave(self, interaction: discord.Interaction):
        if not self.vc:
            await self.bot.db.delete("voice:channel")
            return await ui.respond_text(interaction, "Not connected", "I'm not in a voice channel.")
        await self.disconnect()
        await ui.respond_text(interaction, "Disconnected", "The dispatcher left the voice channel.", ok=True)

    @voice.command(name="say", description="Make the dispatcher say something on the radio")
    @staff_only()
    async def say(self, interaction: discord.Interaction, text: app_commands.Range[str, 1, 400], priority: bool = False):
        if not self.vc:
            return await ui.respond_text(interaction, "Not connected", "Use `/voice join` first.", ok=False)
        await self.speak(text, priority=priority)
        await ui.respond_text(interaction, "Queued", f"> {text}", ok=True)

    @voice.command(name="status", description="Voice connection, TTS and ffmpeg status")
    @staff_only()
    async def status(self, interaction: discord.Interaction):
        vc = self.vc
        lines = [
            f"**Connected:** {vc.channel.mention if vc and vc.channel else 'no'}",
            f"**Latency:** {round(vc.latency * 1000) if vc else '-'} ms",
            f"**ffmpeg:** {'found' if ffmpeg_path() else 'missing'}",
            f"**edge-tts:** {'installed' if edge_tts else 'missing'}",
            f"**Voice:** `{cfg('voice', 'tts_voice', default='en-US-GuyNeural')}`",
            f"**Messages spoken:** {self.spoken} · **Waiting:** {self.queue.qsize()}",
        ]
        if self.last_error:
            lines.append(f"**Last problem:** `{self.last_error[:300]}`")
        await ui.respond(interaction, ui.card(f"{ui.e('radio')} Voice status", banner="voice", lines=lines))


async def setup(bot: CSRPBot):
    await bot.add_cog(Voice(bot))
