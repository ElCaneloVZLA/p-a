"""Offline Windows Spanish Poker Voice Listener & TTS bridge (`System.Speech`).

Provides reliable, zero-cloud, grammar-constrained Spanish card and table-command
recognition (`MS-3082-80-DESK` / `es-*`) plus spoken short feedback (`es-MX` / `es-ES`)
for `desktop.py` (`pywebview` / Edge WebView2) and local browsers where Chromium's
cloud `webkitSpeechRecognition` silently fails without Google API keys.
"""

from __future__ import annotations

import atexit
from collections import deque
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

IDLE_TIMEOUT_S = 22.0


def _build_ps_worker_script(parent_pid: int, use_mic: bool) -> str:
    use_mic_lit = "$true" if use_mic else "$false"
    return f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {{
  [Console]::InputEncoding = [System.Text.Encoding]::UTF8
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
}} catch {{}}

function Emit-Json($hashtable) {{
  $json = ConvertTo-Json -InputObject $hashtable -Compress
  [Console]::Out.WriteLine($json)
  [Console]::Out.Flush()
}}

try {{
  Add-Type -AssemblyName System.Speech
}} catch {{
  Emit-Json @{{ type = 'error'; message = 'System.Speech no está disponible en este Windows.' }}
  exit 1
}}

$recInfo = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
  Where-Object {{ $_.Culture.TwoLetterISOLanguageName -eq 'es' }} |
  Select-Object -First 1

if (-not $recInfo) {{
  Emit-Json @{{ type = 'error'; message = 'Instala el idioma Español (Reconocimiento de voz) en Configuración de Windows.' }}
  exit 1
}}

$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine($recInfo.Id)
$culture = $recInfo.Culture

# Ranks & Suits tailored for rapid Caracas/Spanish poker card dictation
$ranks = New-Object System.Speech.Recognition.Choices(@(
  'as','haz','rey','ka','dama','reina','cu','jota','jack',
  'diez','nueve','ocho','siete','seis','cinco','cuatro','tres','dos'
))
$ranksPair = New-Object System.Speech.Recognition.Choices(@(
  'ases','as','reyes','rey','damas','dama','reinas','reina','jotas','jota',
  'dieces','diez','nueves','nueve','ochos','ocho','sietes','siete',
  'seises','seis','cincos','cinco','cuatros','cuatro','treses','tres','doses','dos'
))
$suits = New-Object System.Speech.Recognition.Choices(@(
  'picas','pica','espadas','espada','negra','negro',
  'corazones','corazon','roja','rojo',
  'diamantes','diamante','cocos','coco','rombos','rombo','azul',
  'treboles','trebol','flores','flor','verde'
))
$prep = New-Object System.Speech.Recognition.Choices(@('de','del'))
$conj = New-Object System.Speech.Recognition.Choices(@('y','con'))

# Single card: "as [de] picas"
$cardUnit = New-Object System.Speech.Recognition.GrammarBuilder
$cardUnit.Culture = $culture
$cardUnit.Append($ranks)
$cardUnit.Append($prep, 0, 1)
$cardUnit.Append($suits)

# 2 cards in one breath: "as picas [y] dama corazones"
$gb2 = New-Object System.Speech.Recognition.GrammarBuilder
$gb2.Culture = $culture
$gb2.Append($cardUnit)
$gb2.Append($conj, 0, 1)
$gb2.Append($cardUnit)

# 3 flop cards in one breath: "as trebol ocho trebol dos picas"
$gb3 = New-Object System.Speech.Recognition.GrammarBuilder
$gb3.Culture = $culture
$gb3.Append($cardUnit)
$gb3.Append($conj, 0, 1)
$gb3.Append($cardUnit)
$gb3.Append($conj, 0, 1)
$gb3.Append($cardUnit)

# Suited 2-card shorthand: "as [y] dama [de] picas" or "as dama mismo palo"
$gbSuited = New-Object System.Speech.Recognition.GrammarBuilder
$gbSuited.Culture = $culture
$gbSuited.Append($ranks)
$gbSuited.Append($conj, 0, 1)
$gbSuited.Append($ranks)
$gbSuited.Append($prep, 0, 1)
$gbSuited.Append($suits)

$sameSuitTail = New-Object System.Speech.Recognition.Choices(@('mismo palo','del mismo palo','distinto palo','diferente palo'))
$gbComboSuit = New-Object System.Speech.Recognition.GrammarBuilder
$gbComboSuit.Culture = $culture
$gbComboSuit.Append($ranks)
$gbComboSuit.Append($conj, 0, 1)
$gbComboSuit.Append($ranks)
$gbComboSuit.Append($sameSuitTail)

# Pocket pair without or with suits: "par de ochos" / "par de ases pica corazon"
$pairWord = New-Object System.Speech.Recognition.Choices(@('par','pareja'))
$gbPairPlain = New-Object System.Speech.Recognition.GrammarBuilder
$gbPairPlain.Culture = $culture
$gbPairPlain.Append($pairWord)
$gbPairPlain.Append($prep, 0, 1)
$gbPairPlain.Append($ranksPair)

$gbPairSuited = New-Object System.Speech.Recognition.GrammarBuilder
$gbPairSuited.Culture = $culture
$gbPairSuited.Append($pairWord)
$gbPairSuited.Append($prep, 0, 1)
$gbPairSuited.Append($ranksPair)
$gbPairSuited.Append($suits)
$gbPairSuited.Append($conj, 0, 1)
$gbPairSuited.Append($suits)

# Table & correction commands
$cmds = New-Object System.Speech.Recognition.Choices(@(
  'mano','nueva','nueva mano','otra mano','mano nueva','reiniciar','paso','siguiente mano',
  'borrar','borrar ultima','borrar carta','quitar carta','atras','deshacer',
  'limpiar mesa','borrar mesa',
  'nadie','nadie subio','pasaron','subieron','una subida','resubieron','me resubieron','all in','todo adentro',
  'veinticinco','veinticinco por ciento','cincuenta','cincuenta por ciento',
  'setenta y cinco','setenta y cinco por ciento','cien por ciento','bote entero',
  'un rival','solo un rival','dos rivales','tres rivales','cuatro rivales','cinco rivales','varios rivales','multibote','mano a mano','uno contra uno',
  'rival uno','rivales uno','rival dos','rivales dos','rival tres','rivales tres','rival cuatro','rivales cuatro',
  'queda uno','queda un rival','quedan dos','quedan dos rivales','quedan tres','quedan tres rivales','quedan cuatro','quedan cuatro rivales',
  'quedamos dos','quedamos tres','quedamos cuatro','contra uno','contra dos','contra tres','contra cuatro',
  'cuatro jugadores','cinco jugadores','seis jugadores',
  'boton','ciega grande','ciega chica','antes del boton','posicion media','primero en hablar',
  'rival pagador','rival cerrado','rival loco','rival normal'
))
$gbCmd = New-Object System.Speech.Recognition.GrammarBuilder
$gbCmd.Culture = $culture
$gbCmd.Append($cmds)

# Spoken whole & decimal numbers for "bote <número>" and "call <número>" (100% flat Choices[string[]] — zero nested SRGS sub-rule refs)
$unitWords = @('cero','uno','dos','tres','cuatro','cinco','seis','siete','ocho','nueve')
$w10_29 = @(
  'diez','once','doce','trece','catorce','quince','dieciseis','diecisiete','dieciocho','diecinueve',
  'veinte','veintiuno','veintidos','veintitres','veinticuatro','veinticinco','veintiseis','veintisiete','veintiocho','veintinueve'
)
$tensWords = @('treinta','cuarenta','cincuenta','sesenta','setenta','ochenta','noventa')

$list10_99 = New-Object System.Collections.Generic.List[string]
foreach ($w in $w10_29) {{ $list10_99.Add($w) }}
foreach ($tw in $tensWords) {{
  $list10_99.Add($tw)
  for ($u = 1; $u -le 9; $u++) {{
    $list10_99.Add(($tw + ' y ' + $unitWords[$u]))
    if ($u -eq 1) {{ $list10_99.Add(($tw + ' y un')) }}
  }}
}}

$list1_99 = New-Object System.Collections.Generic.List[string]
$list1_99.Add('un')
for ($u = 1; $u -le 9; $u++) {{ $list1_99.Add($unitWords[$u]) }}
foreach ($w in $list10_99) {{ $list1_99.Add($w) }}

$list0_99 = New-Object System.Collections.Generic.List[string]
$list0_99.Add('cero')
foreach ($w in $list1_99) {{ $list0_99.Add($w) }}

$listFrac = New-Object System.Collections.Generic.List[string]
foreach ($w in $unitWords) {{ $listFrac.Add($w) }}
foreach ($w in $list10_99) {{ $listFrac.Add($w) }}
for ($a = 0; $a -le 9; $a++) {{
  for ($b = 0; $b -le 9; $b++) {{
    $listFrac.Add(($unitWords[$a] + ' ' + $unitWords[$b]))
  }}
}}

$listSpecial = New-Object System.Collections.Generic.List[string]
$listSpecial.Add('medio')
$listSpecial.Add('gratis')
$listSpecial.Add('un y medio')
for ($u = 1; $u -le 9; $u++) {{ $listSpecial.Add(($unitWords[$u] + ' y medio')) }}
foreach ($c in @('cinco','diez','quince','veinte','veinticinco','treinta','cuarenta','cincuenta','sesenta','setenta y cinco','ochenta','noventa')) {{
  $listSpecial.Add(($c + ' centavos'))
}}

$ch0_99 = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$list0_99.ToArray())
$ch1_99 = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$list1_99.ToArray())
$ch10_99 = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$list10_99.ToArray())
$chFrac = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$listFrac.ToArray())
$chSpecial = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$listSpecial.ToArray())
$chHundreds = New-Object System.Speech.Recognition.Choices(@(
  'cien','ciento','doscientos','trescientos','cuatrocientos','quinientos','seiscientos','setecientos','ochocientos','novecientos'
))
$decSep = New-Object System.Speech.Recognition.Choices(@('punto','coma','con'))
$amtPrefix = New-Object System.Speech.Recognition.Choices(@(
  'bote','bote de','pozo','call','col','cal','pagar','igualar','cobran'
))
$potPrefix = New-Object System.Speech.Recognition.Choices(@('bote','bote de','pozo'))
$callPrefix = New-Object System.Speech.Recognition.Choices(@('call','col','cal','pagar','igualar','cobran'))

# 1) Whole 0..99 or implicit cents ("bote doce", "bote dos cincuenta", "call cero cincuenta")
$gbAmtWholeOrImp = New-Object System.Speech.Recognition.GrammarBuilder
$gbAmtWholeOrImp.Culture = $culture
$gbAmtWholeOrImp.Append($amtPrefix)
$gbAmtWholeOrImp.Append($ch0_99)
$gbAmtWholeOrImp.Append($ch10_99, 0, 1)

# 2) Hundreds 100..999 ("bote cien", "bote doscientos cincuenta")
$gbAmtHundreds = New-Object System.Speech.Recognition.GrammarBuilder
$gbAmtHundreds.Culture = $culture
$gbAmtHundreds.Append($amtPrefix)
$gbAmtHundreds.Append($chHundreds)
$gbAmtHundreds.Append($ch1_99, 0, 1)

# 3) Explicit decimals ("bote dos punto cinco", "bote dos coma cuarenta y cinco", "col uno punto veinte", "bote punto cincuenta")
$gbAmtDec = New-Object System.Speech.Recognition.GrammarBuilder
$gbAmtDec.Culture = $culture
$gbAmtDec.Append($amtPrefix)
$gbAmtDec.Append($ch0_99, 0, 1)
$gbAmtDec.Append($decSep)
$gbAmtDec.Append($chFrac)

# 4) Special phrases ("bote tres y medio", "bote medio", "call gratis", "call cincuenta centavos")
$gbAmtSpecial = New-Object System.Speech.Recognition.GrammarBuilder
$gbAmtSpecial.Culture = $culture
$gbAmtSpecial.Append($amtPrefix)
$gbAmtSpecial.Append($chSpecial)

# 5) Combined pot + call in one breath ("bote cuatro [y] col dos", "bote cuatro [y] col uno punto cinco", "bote dos cincuenta [y] col uno veinte")
$gbPair1 = New-Object System.Speech.Recognition.GrammarBuilder
$gbPair1.Culture = $culture
$gbPair1.Append($potPrefix)
$gbPair1.Append($ch0_99)
$gbPair1.Append($ch10_99, 0, 1)
$gbPair1.Append($conj, 0, 1)
$gbPair1.Append($callPrefix)
$gbPair1.Append($ch0_99)
$gbPair1.Append($ch10_99, 0, 1)

$gbPair2 = New-Object System.Speech.Recognition.GrammarBuilder
$gbPair2.Culture = $culture
$gbPair2.Append($potPrefix)
$gbPair2.Append($ch0_99)
$gbPair2.Append($ch10_99, 0, 1)
$gbPair2.Append($conj, 0, 1)
$gbPair2.Append($callPrefix)
$gbPair2.Append($ch0_99)
$gbPair2.Append($decSep)
$gbPair2.Append($chFrac)

$gbPair3 = New-Object System.Speech.Recognition.GrammarBuilder
$gbPair3.Culture = $culture
$gbPair3.Append($potPrefix)
$gbPair3.Append($ch0_99)
$gbPair3.Append($decSep)
$gbPair3.Append($chFrac)
$gbPair3.Append($conj, 0, 1)
$gbPair3.Append($callPrefix)
$gbPair3.Append($ch0_99)
$gbPair3.Append($ch10_99, 0, 1)

$gbPair4 = New-Object System.Speech.Recognition.GrammarBuilder
$gbPair4.Culture = $culture
$gbPair4.Append($potPrefix)
$gbPair4.Append($ch0_99)
$gbPair4.Append($decSep)
$gbPair4.Append($chFrac)
$gbPair4.Append($conj, 0, 1)
$gbPair4.Append($callPrefix)
$gbPair4.Append($ch0_99)
$gbPair4.Append($decSep)
$gbPair4.Append($chFrac)

try {{
  foreach ($gb in @(
    $cardUnit, $gb2, $gb3, $gbSuited, $gbComboSuit, $gbPairPlain, $gbPairSuited, $gbCmd,
    $gbAmtWholeOrImp, $gbAmtHundreds, $gbAmtDec, $gbAmtSpecial,
    $gbPair1, $gbPair2, $gbPair3, $gbPair4
  )) {{
    $engine.LoadGrammar((New-Object System.Speech.Recognition.Grammar($gb)))
  }}
}} catch {{
  Emit-Json @{{ type = 'error'; message = ('Error cargando gramática de voz: ' + $_.Exception.Message) }}
  $engine.Dispose()
  exit 1
}}

$engine.InitialSilenceTimeout = [TimeSpan]::Zero
$engine.BabbleTimeout = [TimeSpan]::Zero
$engine.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(220)
$engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(340)

$useMic = {use_mic_lit}
if ($useMic) {{
  try {{
    $engine.SetInputToDefaultAudioDevice()
    $engine.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
  }} catch {{
    Emit-Json @{{ type = 'error'; message = ('No se pudo abrir tu micrófono en Windows: ' + $_.Exception.Message) }}
    $engine.Dispose()
    exit 1
  }}
}}

$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$esVoices = @($synth.GetInstalledVoices() | Where-Object {{ $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq 'es' }})
$chosenVoice = ''
if ($esVoices.Count -gt 0) {{
  $mx = $esVoices | Where-Object {{ $_.VoiceInfo.Culture.Name -like 'es-MX*' }} | Select-Object -First 1
  $pick = if ($mx) {{ $mx }} else {{ $esVoices[0] }}
  $chosenVoice = $pick.VoiceInfo.Name
  $synth.SelectVoice($chosenVoice)
}}
$synth.Rate = 2
if (-not $useMic) {{
  $synth.SetOutputToNull()
}}

Register-ObjectEvent -InputObject $engine -EventName SpeechRecognized -SourceIdentifier 'PA_Rec' | Out-Null
Register-ObjectEvent -InputObject $engine -EventName SpeechHypothesized -SourceIdentifier 'PA_Hyp' | Out-Null

$timer = New-Object System.Timers.Timer(140)
$timer.AutoReset = $true
Register-ObjectEvent -InputObject $timer -EventName Elapsed -SourceIdentifier 'PA_Tick' | Out-Null
$timer.Start()

Emit-Json @{{
  type = 'ready'
  recognizer = $recInfo.Id
  culture = $recInfo.Culture.Name
  tts_voice = $chosenVoice
  use_mic = $useMic
}}

$parentPid = {int(parent_pid)}
$mutedUntil = [DateTime]::UtcNow
$lastLevel = -1
$tickCount = 0
$stdinReader = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [System.Text.Encoding]::UTF8, $false, 128)
$readTask = $stdinReader.ReadLineAsync()
$running = $true

while ($running) {{
  $ev = Wait-Event -Timeout 1
  while ($null -ne $ev) {{
    $src = $ev.SourceIdentifier
    $evArgs = $ev.SourceEventArgs
    Remove-Event -EventIdentifier $ev.EventIdentifier -ErrorAction SilentlyContinue

    if ($src -eq 'PA_Rec' -and $null -ne $evArgs -and $null -ne $evArgs.Result) {{
      $isSpeaking = ($synth.State -eq [System.Speech.Synthesis.SynthesizerState]::Speaking)
      if (-not $isSpeaking -and ([DateTime]::UtcNow -ge $mutedUntil)) {{
        $txt = [string]$evArgs.Result.Text
        $conf = [math]::Round([double]$evArgs.Result.Confidence, 3)
        if ($conf -ge 0.40) {{
          Emit-Json @{{ type = 'recognized'; text = $txt; confidence = $conf }}
        }} elseif ($conf -ge 0.18) {{
          Emit-Json @{{ type = 'low_conf'; text = $txt; confidence = $conf }}
        }}
      }}
    }} elseif ($src -eq 'PA_Hyp' -and $null -ne $evArgs -and $null -ne $evArgs.Result) {{
      $isSpeaking = ($synth.State -eq [System.Speech.Synthesis.SynthesizerState]::Speaking)
      if (-not $isSpeaking -and ([DateTime]::UtcNow -ge $mutedUntil)) {{
        Emit-Json @{{ type = 'hyp'; text = [string]$evArgs.Result.Text }}
      }}
    }}
    $ev = Get-Event -ErrorAction SilentlyContinue | Select-Object -First 1
  }}

  if ($readTask.IsCompleted) {{
    $cmdLine = $readTask.Result
    if ($null -eq $cmdLine -or $cmdLine -eq 'QUIT') {{
      $running = $false
      break
    }}
    if ($cmdLine.StartsWith('SPEAK:')) {{
      $phrase = $cmdLine.Substring(6).Trim()
      if ($phrase.Length -gt 0) {{
        try {{
          $synth.SpeakAsyncCancelAll()
          $mutedUntil = [DateTime]::UtcNow.AddMilliseconds(1800)
          $null = $synth.SpeakAsync($phrase)
        }} catch {{}}
      }}
    }} elseif ($cmdLine.StartsWith('EMULATE:')) {{
      $phrase = $cmdLine.Substring(8).Trim()
      if ($phrase.Length -gt 0) {{
        $emu = $engine.EmulateRecognize($phrase)
        if (-not $emu) {{
          Emit-Json @{{ type = 'unmatched'; text = $phrase }}
        }}
      }}
    }}
    $readTask = $stdinReader.ReadLineAsync()
  }}

  if ($useMic) {{
    $lvl = [int]$engine.AudioLevel
    if ($lvl -ne $lastLevel) {{
      $lastLevel = $lvl
      Emit-Json @{{ type = 'level'; level = $lvl }}
    }}
  }}

  if ($synth.State -eq [System.Speech.Synthesis.SynthesizerState]::Speaking) {{
    $mutedUntil = [DateTime]::UtcNow.AddMilliseconds(380)
  }}

  $tickCount++
  if (($tickCount % 14) -eq 0) {{
    if (-not (Get-Process -Id $parentPid -ErrorAction SilentlyContinue)) {{
      $running = $false
      break
    }}
  }}
}}

try {{ $timer.Stop(); $timer.Dispose() }} catch {{}}
try {{ Unregister-Event -SourceIdentifier 'PA_Rec' -ErrorAction SilentlyContinue }} catch {{}}
try {{ Unregister-Event -SourceIdentifier 'PA_Hyp' -ErrorAction SilentlyContinue }} catch {{}}
try {{ Unregister-Event -SourceIdentifier 'PA_Tick' -ErrorAction SilentlyContinue }} catch {{}}
try {{ if ($useMic) {{ $engine.RecognizeAsyncCancel() }} }} catch {{}}
try {{ $synth.SpeakAsyncCancelAll(); $synth.Dispose() }} catch {{}}
try {{ $engine.Dispose() }} catch {{}}
"""


class WindowsVoiceListener:
    """Manages an on-demand hidden Windows System.Speech worker process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._script_path: Path | None = None
        self._use_mic: bool = True
        self._ready_event = threading.Event()
        self._events: deque[dict[str, Any]] = deque(maxlen=160)
        self._seq: int = 0
        self._audio_level: int = 0
        self._hypothesis: str = ""
        self._recognizer: str = ""
        self._culture: str = ""
        self._tts_voice: str = ""
        self._error: str | None = None
        self._last_activity_ts: float = 0.0
        atexit.register(self.stop)

    @property
    def is_windows(self) -> bool:
        return sys.platform == "win32"

    def _is_alive_unlocked(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, use_mic: bool = True, wait_ready_s: float = 6.0) -> dict[str, Any]:
        if not self.is_windows:
            return {
                "ok": False,
                "supported": False,
                "mode": "browser_fallback",
                "error": "Reconocimiento nativo solo disponible en Windows.",
            }

        with self._lock:
            self._last_activity_ts = time.monotonic()
            if self._is_alive_unlocked() and self._use_mic == use_mic and not self._error:
                return self._status_unlocked()

            self._stop_unlocked()
            self._use_mic = use_mic
            self._error = None
            self._audio_level = 0
            self._hypothesis = ""
            self._ready_event.clear()

            ps_script = _build_ps_worker_script(parent_pid=os.getpid(), use_mic=use_mic)
            script_path = Path(tempfile.gettempdir()) / f"pa_voice_worker_{os.getpid()}.ps1"
            try:
                script_path.write_text(ps_script, encoding="utf-8-sig")
            except OSError as exc:
                self._error = f"No se pudo preparar el script de voz local: {exc}"
                return self._status_unlocked()

            self._script_path = script_path
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

            try:
                self._proc = subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-NonInteractive",
                        "-OutputFormat",
                        "Text",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(script_path),
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=creationflags,
                )
            except OSError as exc:
                self._error = f"No se pudo iniciar el motor de voz local: {exc}"
                self._proc = None
                return self._status_unlocked()

            proc_ref = self._proc
            threading.Thread(
                target=self._stdout_reader,
                args=(proc_ref,),
                name="pa-voice-reader",
                daemon=True,
            ).start()
            if use_mic:
                threading.Thread(
                    target=self._idle_watchdog,
                    args=(proc_ref,),
                    name="pa-voice-watchdog",
                    daemon=True,
                ).start()

        self._ready_event.wait(timeout=wait_ready_s)
        with self._lock:
            self._last_activity_ts = time.monotonic()
            return self._status_unlocked()

    def _stdout_reader(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue

            mtype = msg.get("type")
            with self._lock:
                if proc is not self._proc:
                    break
                if mtype == "ready":
                    self._recognizer = str(msg.get("recognizer", ""))
                    self._culture = str(msg.get("culture", ""))
                    self._tts_voice = str(msg.get("tts_voice", ""))
                    self._ready_event.set()
                elif mtype == "error":
                    self._error = str(msg.get("message", "Error de micrófono."))
                    self._seq += 1
                    self._events.append(
                        {
                            "seq": self._seq,
                            "type": "error",
                            "text": self._error,
                            "ts": round(time.time(), 3),
                        }
                    )
                    self._ready_event.set()
                elif mtype == "level":
                    self._audio_level = int(msg.get("level", 0))
                elif mtype == "hyp":
                    self._hypothesis = str(msg.get("text", ""))
                elif mtype in ("recognized", "low_conf", "unmatched"):
                    self._hypothesis = ""
                    self._seq += 1
                    self._events.append(
                        {
                            "seq": self._seq,
                            "type": mtype,
                            "text": str(msg.get("text", "")),
                            "confidence": float(msg.get("confidence", 0.0)),
                            "ts": round(time.time(), 3),
                        }
                    )
        self._ready_event.set()

    def _idle_watchdog(self, proc: subprocess.Popen[str]) -> None:
        while proc.poll() is None:
            time.sleep(2.0)
            with self._lock:
                if proc is not self._proc:
                    return
                if time.monotonic() - self._last_activity_ts > IDLE_TIMEOUT_S:
                    self._stop_unlocked()
                    return

    def _send_line_unlocked(self, line: str) -> bool:
        if not self._is_alive_unlocked() or self._proc is None or self._proc.stdin is None:
            return False
        try:
            self._proc.stdin.write(line + "\n")
            self._proc.stdin.flush()
            return True
        except OSError:
            return False

    def speak(self, text: str) -> dict[str, Any]:
        clean = " ".join(str(text or "").strip().splitlines()).strip()
        if not clean:
            return {"ok": False}
        with self._lock:
            self._last_activity_ts = time.monotonic()
            sent = self._send_line_unlocked(f"SPEAK:{clean}")
            return {"ok": sent, "tts_voice": self._tts_voice}

    def emulate(self, phrase: str, timeout_s: float = 5.0) -> dict[str, Any]:
        """Feed a simulated phrase through the compiled Windows grammar (for deterministic tests)."""
        clean = " ".join(str(phrase or "").strip().splitlines()).strip()
        if not clean:
            return {"ok": False, "matched": False}
        with self._lock:
            if not self._is_alive_unlocked():
                pass
            before_seq = self._seq
            self._last_activity_ts = time.monotonic()
            sent = self._send_line_unlocked(f"EMULATE:{clean}")
        if not sent:
            st = self.start(use_mic=False)
            if not st.get("ok"):
                return {"ok": False, "matched": False, "error": st.get("error")}
            with self._lock:
                before_seq = self._seq
                if not self._send_line_unlocked(f"EMULATE:{clean}"):
                    return {"ok": False, "matched": False}

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            with self._lock:
                for ev in self._events:
                    if ev["seq"] > before_seq:
                        return {
                            "ok": True,
                            "matched": ev["type"] == "recognized",
                            "event": ev,
                        }
            time.sleep(0.025)
        return {"ok": False, "matched": False, "error": "Timeout esperando respuesta de gramática."}

    def poll_events(self, after_seq: int = 0) -> dict[str, Any]:
        with self._lock:
            self._last_activity_ts = time.monotonic()
            items = [ev for ev in self._events if ev["seq"] > after_seq]
            status = self._status_unlocked()
            status["events"] = items
            return status

    def _status_unlocked(self) -> dict[str, Any]:
        running = self._is_alive_unlocked() and self._error is None
        return {
            "ok": running,
            "supported": self.is_windows,
            "running": running,
            "mode": "windows_native" if self.is_windows else "browser_fallback",
            "recognizer": self._recognizer,
            "culture": self._culture,
            "tts_voice": self._tts_voice,
            "audio_level": self._audio_level,
            "hypothesis": self._hypothesis,
            "latest_seq": self._seq,
            "error": self._error,
        }

    def _stop_unlocked(self) -> None:
        proc = self._proc
        script_path = self._script_path
        self._proc = None
        self._script_path = None
        self._audio_level = 0
        self._hypothesis = ""
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.write("QUIT\n")
                    proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=0.8)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
        if proc is not None and proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if script_path is not None:
            try:
                script_path.unlink(missing_ok=True)
            except OSError:
                pass

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._stop_unlocked()
            return {
                "ok": True,
                "running": False,
                "latest_seq": self._seq,
            }


VOICE_LISTENER = WindowsVoiceListener()
