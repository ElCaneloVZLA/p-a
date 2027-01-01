"""Offline Windows Spanish Poker Voice Listener & TTS bridge (`System.Speech`).

Provides reliable, zero-cloud, grammar-constrained Spanish card and natural table-narration
recognition (`MS-3082-80-DESK` / `es-*`), walkie-talkie PTT gating, acoustic disambiguation
between «A» (As) and «Ka» (Rey), plus spoken short feedback (`es-MX` / `es-ES`).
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

IDLE_TIMEOUT_S = 360.0
DEFAULT_MIN_CONF = 0.38


def _clamp_min_conf(val: float | None) -> float:
    if val is None:
        return DEFAULT_MIN_CONF
    return round(max(0.20, min(0.85, float(val))), 2)


def _build_ps_worker_script(
    parent_pid: int,
    use_mic: bool,
    initial_gate_open: bool = True,
    initial_min_conf: float = DEFAULT_MIN_CONF,
) -> str:
    use_mic_lit = "$true" if use_mic else "$false"
    gate_lit = "$true" if initial_gate_open else "$false"
    min_conf_lit = f"{_clamp_min_conf(initial_min_conf):.2f}"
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

# Ranks & Suits tailored for rapid Caracas/Spanish poker card dictation (explicit 'a' + 'as' vs 'ka' + 'rey')
$ranks = New-Object System.Speech.Recognition.Choices(@(
  'as','a','la a','el as','un as','haz',
  'rey','ka','el rey','la ka',
  'dama','reina','la dama','la reina','cu','la cu',
  'jota','la jota','jack',
  'diez','el diez','nueve','ocho','siete','seis','cinco','cuatro','tres','dos'
))
$ranksPair = New-Object System.Speech.Recognition.Choices(@(
  'ases','as','a','las a','reyes','rey','kas','ka','damas','dama','reinas','reina','jotas','jota',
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
$cardIntro = New-Object System.Speech.Recognition.Choices(@(
  'tengo','llevo','mis cartas','mis cartas son','me salio','me dieron',
  'salio','salieron','en la mesa','mesa',
  'flop','en el flop','el flop es','salio en el flop',
  'turn','en el turn','salio en el turn',
  'river','en el river','salio en el river'
))

# Single card: "[tengo/salió] a/as [de] picas"
$gb1 = New-Object System.Speech.Recognition.GrammarBuilder
$gb1.Culture = $culture
$gb1.Append($cardIntro, 0, 1)
$gb1.Append($ranks)
$gb1.Append($prep, 0, 1)
$gb1.Append($suits)

# 2 cards in one breath: "[tengo] a de picas [y] dama de corazones"
$gb2 = New-Object System.Speech.Recognition.GrammarBuilder
$gb2.Culture = $culture
$gb2.Append($cardIntro, 0, 1)
$gb2.Append($ranks)
$gb2.Append($prep, 0, 1)
$gb2.Append($suits)
$gb2.Append($conj, 0, 1)
$gb2.Append($ranks)
$gb2.Append($prep, 0, 1)
$gb2.Append($suits)

# 3 flop cards in one breath: "[en el flop] a trebol ocho trebol dos picas"
$gb3 = New-Object System.Speech.Recognition.GrammarBuilder
$gb3.Culture = $culture
$gb3.Append($cardIntro, 0, 1)
$gb3.Append($ranks)
$gb3.Append($prep, 0, 1)
$gb3.Append($suits)
$gb3.Append($conj, 0, 1)
$gb3.Append($ranks)
$gb3.Append($prep, 0, 1)
$gb3.Append($suits)
$gb3.Append($conj, 0, 1)
$gb3.Append($ranks)
$gb3.Append($prep, 0, 1)
$gb3.Append($suits)

# Suited 2-card shorthand: "[tengo] a [y] dama [de] picas" or "a dama mismo palo"
$gbSuited = New-Object System.Speech.Recognition.GrammarBuilder
$gbSuited.Culture = $culture
$gbSuited.Append($cardIntro, 0, 1)
$gbSuited.Append($ranks)
$gbSuited.Append($conj, 0, 1)
$gbSuited.Append($ranks)
$gbSuited.Append($prep, 0, 1)
$gbSuited.Append($suits)

$sameSuitTail = New-Object System.Speech.Recognition.Choices(@('mismo palo','del mismo palo','distinto palo','diferente palo'))
$gbComboSuit = New-Object System.Speech.Recognition.GrammarBuilder
$gbComboSuit.Culture = $culture
$gbComboSuit.Append($cardIntro, 0, 1)
$gbComboSuit.Append($ranks)
$gbComboSuit.Append($conj, 0, 1)
$gbComboSuit.Append($ranks)
$gbComboSuit.Append($sameSuitTail)

# Pocket pair without or with suits: "[tengo] par de ochos" / "par de ases pica corazon"
$pairWord = New-Object System.Speech.Recognition.Choices(@('par','pareja'))
$gbPairPlain = New-Object System.Speech.Recognition.GrammarBuilder
$gbPairPlain.Culture = $culture
$gbPairPlain.Append($cardIntro, 0, 1)
$gbPairPlain.Append($pairWord)
$gbPairPlain.Append($prep, 0, 1)
$gbPairPlain.Append($ranksPair)

$gbPairSuited = New-Object System.Speech.Recognition.GrammarBuilder
$gbPairSuited.Culture = $culture
$gbPairSuited.Append($cardIntro, 0, 1)
$gbPairSuited.Append($pairWord)
$gbPairSuited.Append($prep, 0, 1)
$gbPairSuited.Append($ranksPair)
$gbPairSuited.Append($suits)
$gbPairSuited.Append($conj, 0, 1)
$gbPairSuited.Append($suits)

# Table, natural rivals, step-undo, rank-fix & optional hero-action commands
$cmds = New-Object System.Speech.Recognition.Choices(@(
  'mano','nueva','nueva mano','otra mano','mano nueva','reiniciar','paso','siguiente mano',
  'borrar','borrar ultima','borrar carta','quitar carta','atras','deshacer',
  'borra eso','borrar eso','quita eso','quitar eso','deshacer paso','corrige eso',
  'era as','no era as','es un as','era una a','cambia a as',
  'era ka','era rey','no era rey','cambia a rey','era dama','era reina','era jota','era diez',
  'limpiar mesa','borrar mesa',
  'nadie','nadie subio','nadie aposto','pasaron','me toca gratis','gratis',
  'subieron','una subida','resubieron','me resubieron','all in','todo adentro','fue all in',
  'otro pago','y otro pago','el otro pago','otro igualo','y otro igualo','otro rival pago','uno pago','un rival pago','dos pagaron',
  'otro subio','y otro subio','el otro subio','otro resubio','y otro resubio','otro fue all in','y otro fue all in',
  'yo pague','pague','yo iguale','yo subi','subi','yo aposte','yo pase','yo me retire','me retire','foldee',
  'veinticinco','veinticinco por ciento','cincuenta','cincuenta por ciento','medio bote',
  'setenta y cinco','setenta y cinco por ciento','cien por ciento','bote entero',
  'un rival','solo un rival','hay un rival','solo hay un rival','quede contra uno','quede con uno','somos dos',
  'dos rivales','hay dos rivales','tengo dos rivales','contra dos rivales','somos tres','tres en la mano',
  'tres rivales','hay tres rivales','tengo tres rivales','somos cuatro','cuatro rivales','hay cuatro rivales','cinco rivales','varios rivales','hay varios rivales','multibote',
  'mano a mano','uno contra uno',
  'rival uno','rivales uno','rival dos','rivales dos','rival tres','rivales tres','rival cuatro','rivales cuatro',
  'queda uno','queda un rival','quedan dos','quedan dos rivales','quedan tres','quedan tres rivales','quedan cuatro','quedan cuatro rivales',
  'quedamos dos','quedamos tres','quedamos cuatro','contra uno','contra dos','contra tres','contra cuatro',
  'cuatro jugadores','cinco jugadores','seis jugadores',
  'boton','estoy en boton','soy boton','ciega grande','soy ciega grande','estoy en ciega grande',
  'ciega chica','soy ciega chica','antes del boton','posicion media','primero en hablar','hablo de primero',
  'rival pagador','rival cerrado','rival loco','rival normal',
  'pausa micro','pausar micro','silencio','silenciar micro','modo silencio','calla micro'
))
$gbCmd = New-Object System.Speech.Recognition.GrammarBuilder
$gbCmd.Culture = $culture
$gbCmd.Append($cmds)

# Spoken whole & decimal numbers (100% flat Choices[string[]] — zero nested SRGS sub-rule refs)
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
foreach ($c in @('cinco','diez','doce','catorce','quince','dieciseis','dieciocho','veinte','veinticinco','treinta','treinta y cinco','cuarenta','cuarenta y cinco','cincuenta','sesenta','setenta','setenta y cinco','ochenta','noventa')) {{
  $listSpecial.Add(($c + ' centavos'))
}}

$pctBaseList = @(
  'diez por ciento','quince por ciento','veinte por ciento','veinticinco por ciento',
  'treinta por ciento','treinta y tres por ciento','cuarenta por ciento','cincuenta por ciento',
  'sesenta por ciento','sesenta y seis por ciento','setenta por ciento','setenta y cinco por ciento',
  'ochenta por ciento','noventa por ciento','cien por ciento','ciento cincuenta por ciento','doscientos por ciento',
  'medio bote','un tercio','dos tercios','tres cuartos','bote entero','el bote','el doble','al doble','el triple'
)

$listOtherTail = New-Object System.Collections.Generic.List[string]
foreach ($t in @('otro pago','y otro pago','que otro pago','otro igualo','y otro igualo','otro resubio','y otro resubio','otro fue all in','y otro fue all in')) {{
  $listOtherTail.Add($t)
}}
foreach ($p in $pctBaseList) {{
  $listOtherTail.Add(('otro subio ' + $p))
  $listOtherTail.Add(('y otro subio ' + $p))
  $listOtherTail.Add(('que otro subio ' + $p))
  $listOtherTail.Add(('otro subio un ' + $p))
  $listOtherTail.Add(('y otro subio un ' + $p))
  $listOtherTail.Add(('que otro subio un ' + $p))
}}

$ch0_99 = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$list0_99.ToArray())
$ch1_99 = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$list1_99.ToArray())
$ch10_99 = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$list10_99.ToArray())
$chFrac = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$listFrac.ToArray())
$chSpecial = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$listSpecial.ToArray())
$chPct = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$pctBaseList)
$chOtherTail = New-Object System.Speech.Recognition.Choices -ArgumentList (,[string[]]$listOtherTail.ToArray())
$chHundreds = New-Object System.Speech.Recognition.Choices(@(
  'cien','ciento','doscientos','trescientos','cuatrocientos','quinientos','seiscientos','setecientos','ochocientos','novecientos'
))
$decSep = New-Object System.Speech.Recognition.Choices(@('punto','coma','con'))
$amtPrefix = New-Object System.Speech.Recognition.Choices(@(
  'bote','bote de','pozo','call','col','cal','pagar','igualar','cobran'
))
$potPrefix = New-Object System.Speech.Recognition.Choices(@('bote','bote de','pozo'))
$callPrefix = New-Object System.Speech.Recognition.Choices(@('call','col','cal','pagar','igualar','cobran'))

$betRaisePrefix = New-Object System.Speech.Recognition.Choices(@(
  'subio','subio a','subieron','subieron a','uno subio','uno subio a',
  'un rival subio','un rival subio a','el rival subio','el rival subio a',
  'aposto','apostaron','uno aposto','un rival aposto','el rival aposto',
  'me aposto','me apostaron','abrio','abrio a','uno abrio','uno abrio a'
))
$otherRaisePrefix = New-Object System.Speech.Recognition.Choices(@(
  'otro subio','otro subio a','otro subio un','y otro subio','y otro subio a','y otro subio un',
  'que otro subio','que otro subio a','que otro subio un',
  'el otro subio','el otro subio a','otro rival subio','otro rival subio a',
  'otro aposto','otro resubio','otro resubio a','y otro resubio','y otro resubio a',
  'resubio','resubio a','resubieron','resubieron a','me resubio','me resubio a','me resubieron','me resubieron a'
))

# 1) Direct bote / call amounts
$gbAmtWholeOrImp = New-Object System.Speech.Recognition.GrammarBuilder
$gbAmtWholeOrImp.Culture = $culture
$gbAmtWholeOrImp.Append($amtPrefix)
$gbAmtWholeOrImp.Append($ch0_99)
$gbAmtWholeOrImp.Append($ch10_99, 0, 1)

$gbAmtHundreds = New-Object System.Speech.Recognition.GrammarBuilder
$gbAmtHundreds.Culture = $culture
$gbAmtHundreds.Append($amtPrefix)
$gbAmtHundreds.Append($chHundreds)
$gbAmtHundreds.Append($ch1_99, 0, 1)

$gbAmtDec = New-Object System.Speech.Recognition.GrammarBuilder
$gbAmtDec.Culture = $culture
$gbAmtDec.Append($amtPrefix)
$gbAmtDec.Append($ch0_99, 0, 1)
$gbAmtDec.Append($decSep)
$gbAmtDec.Append($chFrac)

$gbAmtSpecial = New-Object System.Speech.Recognition.GrammarBuilder
$gbAmtSpecial.Culture = $culture
$gbAmtSpecial.Append($amtPrefix)
$gbAmtSpecial.Append($chSpecial)

# 2) Combined pot + call in one breath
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

# 3) Natural sequential opponent bet / raise narration ("uno subió cero catorce [que otro subió cincuenta por ciento]")
$gbBetWholeOrImp = New-Object System.Speech.Recognition.GrammarBuilder
$gbBetWholeOrImp.Culture = $culture
$gbBetWholeOrImp.Append($betRaisePrefix)
$gbBetWholeOrImp.Append($ch0_99)
$gbBetWholeOrImp.Append($ch10_99, 0, 1)
$gbBetWholeOrImp.Append($chOtherTail, 0, 1)

$gbBetDec = New-Object System.Speech.Recognition.GrammarBuilder
$gbBetDec.Culture = $culture
$gbBetDec.Append($betRaisePrefix)
$gbBetDec.Append($ch0_99, 0, 1)
$gbBetDec.Append($decSep)
$gbBetDec.Append($chFrac)
$gbBetDec.Append($chOtherTail, 0, 1)

$gbBetSpecial = New-Object System.Speech.Recognition.GrammarBuilder
$gbBetSpecial.Culture = $culture
$gbBetSpecial.Append($betRaisePrefix)
$gbBetSpecial.Append($chSpecial)
$gbBetSpecial.Append($chOtherTail, 0, 1)

$gbBetPct = New-Object System.Speech.Recognition.GrammarBuilder
$gbBetPct.Culture = $culture
$gbBetPct.Append($betRaisePrefix)
$gbBetPct.Append($chPct)
$gbBetPct.Append($chOtherTail, 0, 1)

# 4) Second/other rival raise narration in a separate step ("otro subió cincuenta por ciento" / "otro subió a cero cuarenta y cinco")
$gbOtherWholeOrImp = New-Object System.Speech.Recognition.GrammarBuilder
$gbOtherWholeOrImp.Culture = $culture
$gbOtherWholeOrImp.Append($otherRaisePrefix)
$gbOtherWholeOrImp.Append($ch0_99)
$gbOtherWholeOrImp.Append($ch10_99, 0, 1)

$gbOtherDec = New-Object System.Speech.Recognition.GrammarBuilder
$gbOtherDec.Culture = $culture
$gbOtherDec.Append($otherRaisePrefix)
$gbOtherDec.Append($ch0_99, 0, 1)
$gbOtherDec.Append($decSep)
$gbOtherDec.Append($chFrac)

$gbOtherSpecial = New-Object System.Speech.Recognition.GrammarBuilder
$gbOtherSpecial.Culture = $culture
$gbOtherSpecial.Append($otherRaisePrefix)
$gbOtherSpecial.Append($chSpecial)

$gbOtherPct = New-Object System.Speech.Recognition.GrammarBuilder
$gbOtherPct.Culture = $culture
$gbOtherPct.Append($otherRaisePrefix)
$gbOtherPct.Append($chPct)

# 5) Effective / rival short-stack dictation ("stack 30 ciegas", "tiene dos cincuenta", "quedan veinte ciegas")
$stackPrefix = New-Object System.Speech.Recognition.Choices(@(
  'stack','estac','caja','tiene','efectivo','le queda','le quedan','me queda','me quedan'
))
$stackTail = New-Object System.Speech.Recognition.Choices(@('ciegas','ciega','bb','dolares','dolar','fichas'))
$stackBbOnly = New-Object System.Speech.Recognition.Choices(@('ciegas','bb'))
$quedanWord = New-Object System.Speech.Recognition.Choices(@('quedan'))

$gbStackWhole = New-Object System.Speech.Recognition.GrammarBuilder
$gbStackWhole.Culture = $culture
$gbStackWhole.Append($stackPrefix)
$gbStackWhole.Append($ch0_99)
$gbStackWhole.Append($ch10_99, 0, 1)
$gbStackWhole.Append($stackTail, 0, 1)

$gbStackHundreds = New-Object System.Speech.Recognition.GrammarBuilder
$gbStackHundreds.Culture = $culture
$gbStackHundreds.Append($stackPrefix)
$gbStackHundreds.Append($chHundreds)
$gbStackHundreds.Append($ch1_99, 0, 1)
$gbStackHundreds.Append($stackTail, 0, 1)

$gbStackDec = New-Object System.Speech.Recognition.GrammarBuilder
$gbStackDec.Culture = $culture
$gbStackDec.Append($stackPrefix)
$gbStackDec.Append($ch0_99, 0, 1)
$gbStackDec.Append($decSep)
$gbStackDec.Append($chFrac)
$gbStackDec.Append($stackTail, 0, 1)

$gbQuedanCiegas = New-Object System.Speech.Recognition.GrammarBuilder
$gbQuedanCiegas.Culture = $culture
$gbQuedanCiegas.Append($quedanWord)
$gbQuedanCiegas.Append($ch1_99)
$gbQuedanCiegas.Append($stackBbOnly)

try {{
  foreach ($gb in @(
    $gb1, $gb2, $gb3, $gbSuited, $gbComboSuit, $gbPairPlain, $gbPairSuited, $gbCmd,
    $gbAmtWholeOrImp, $gbAmtHundreds, $gbAmtDec, $gbAmtSpecial,
    $gbPair1, $gbPair2, $gbPair3, $gbPair4,
    $gbBetWholeOrImp, $gbBetDec, $gbBetSpecial, $gbBetPct,
    $gbOtherWholeOrImp, $gbOtherDec, $gbOtherSpecial, $gbOtherPct,
    $gbStackWhole, $gbStackHundreds, $gbStackDec, $gbQuedanCiegas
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
$gateOpen = {gate_lit}
$gateTailUntil = [DateTime]::MinValue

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
  gate_open = $gateOpen
}}

$parentPid = {int(parent_pid)}
$mutedUntil = [DateTime]::UtcNow
$minConf = [double]{min_conf_lit}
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

    $nowUtc = [DateTime]::UtcNow
    $allowNow = (-not $useMic) -or $gateOpen -or ($nowUtc -le $gateTailUntil)

    if ($src -eq 'PA_Rec' -and $null -ne $evArgs -and $null -ne $evArgs.Result) {{
      $isSpeaking = ($synth.State -eq [System.Speech.Synthesis.SynthesizerState]::Speaking)
      if ($allowNow -and (-not $isSpeaking) -and ($nowUtc -ge $mutedUntil)) {{
        $txt = [string]$evArgs.Result.Text
        $conf = [math]::Round([double]$evArgs.Result.Confidence, 3)

        # Acoustic safeguard: prevent breath/glottal onset before vowel 'a' from misfiring as 'ka'
        if ($useMic -and $txt -match '(^|\\s)ka(\\s|$)') {{
          $kaLowWord = $false
          foreach ($wu in $evArgs.Result.Words) {{
            if ($wu.Text -eq 'ka' -and $wu.Confidence -lt 0.72) {{ $kaLowWord = $true }}
          }}
          if ($kaLowWord -and $null -ne $evArgs.Result.Alternates) {{
            foreach ($alt in $evArgs.Result.Alternates) {{
              if ($alt.Text -ne $txt -and ($alt.Text -match '(^|\\s)(a|as|la a|el as|un as)(\\s|$)') -and (($conf - [double]$alt.Confidence) -le 0.16)) {{
                $txt = [string]$alt.Text
                $conf = [math]::Round([double]$alt.Confidence, 3)
                break
              }}
            }}
          }}
        }}

        if ($conf -ge $minConf) {{
          Emit-Json @{{ type = 'recognized'; text = $txt; confidence = $conf }}
        }} elseif ($conf -ge 0.18) {{
          Emit-Json @{{ type = 'low_conf'; text = $txt; confidence = $conf }}
        }}
      }}
    }} elseif ($src -eq 'PA_Hyp' -and $null -ne $evArgs -and $null -ne $evArgs.Result) {{
      $isSpeaking = ($synth.State -eq [System.Speech.Synthesis.SynthesizerState]::Speaking)
      if ($allowNow -and (-not $isSpeaking) -and ($nowUtc -ge $mutedUntil)) {{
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
    if ($cmdLine.StartsWith('GATE:')) {{
      $gArg = $cmdLine.Substring(5).Trim()
      if ($gArg -eq 'OPEN') {{
        $gateOpen = $true
        $gateTailUntil = [DateTime]::MaxValue
        $mutedUntil = [DateTime]::UtcNow
        try {{ $synth.SpeakAsyncCancelAll() }} catch {{}}
      }} elseif ($gArg.StartsWith('CLOSE')) {{
        $gateOpen = $false
        $tailMs = 420
        if ($gArg.Contains(':')) {{
          $parts = $gArg.Split(':')
          try {{ $tailMs = [int]$parts[1] }} catch {{ $tailMs = 420 }}
        }}
        $gateTailUntil = [DateTime]::UtcNow.AddMilliseconds($tailMs)
      }}
    }} elseif ($cmdLine.StartsWith('MINCONF:')) {{
      $mcRaw = $cmdLine.Substring(8).Trim()
      try {{
        $parsedMc = [double]::Parse($mcRaw, [System.Globalization.CultureInfo]::InvariantCulture)
        if ($parsedMc -ge 0.20 -and $parsedMc -le 0.85) {{
          $minConf = $parsedMc
        }}
      }} catch {{}}
    }} elseif ($cmdLine.StartsWith('SPEAK:')) {{
      $phrase = $cmdLine.Substring(6).Trim()
      if ($phrase.Length -gt 0) {{
        try {{
          $synth.SpeakAsyncCancelAll()
          $mutedUntil = [DateTime]::UtcNow.AddMilliseconds(1800)
          $null = $synth.SpeakAsync($phrase)
        }} catch {{}}
      }}
    }} elseif ($cmdLine.StartsWith('STOP_SPEAK')) {{
      try {{
        $synth.SpeakAsyncCancelAll()
        $mutedUntil = [DateTime]::UtcNow
      }} catch {{}}
    }} elseif ($cmdLine.StartsWith('EMULATE:')) {{
      $phrase = $cmdLine.Substring(8).Trim()
      if ($phrase.Length -gt 0) {{
        $prevGate = $gateOpen
        $gateOpen = $true
        $emu = $engine.EmulateRecognize($phrase)
        $gateOpen = $prevGate
        if (-not $emu) {{
          Emit-Json @{{ type = 'unmatched'; text = $phrase }}
        }}
      }}
    }}
    $readTask = $stdinReader.ReadLineAsync()
  }}

  if ($useMic) {{
    $rawLvl = [int]$engine.AudioLevel
    $lvl = if ($gateOpen -or ([DateTime]::UtcNow -le $gateTailUntil)) {{ $rawLvl }} else {{ 0 }}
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
    """Manages an on-demand hidden Windows System.Speech worker process with walkie-talkie gating."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._script_path: Path | None = None
        self._use_mic: bool = True
        self._gate_open: bool = True
        self._min_conf: float = DEFAULT_MIN_CONF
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

    def start(
        self,
        use_mic: bool = True,
        wait_ready_s: float = 6.0,
        initial_gate_open: bool = True,
        min_conf: float | None = None,
    ) -> dict[str, Any]:
        if not self.is_windows:
            return {
                "ok": False,
                "supported": False,
                "mode": "browser_fallback",
                "error": "Reconocimiento nativo solo disponible en Windows.",
            }

        target_mc = _clamp_min_conf(min_conf) if min_conf is not None else self._min_conf

        with self._lock:
            self._last_activity_ts = time.monotonic()
            if self._is_alive_unlocked() and self._use_mic == use_mic and not self._error:
                if abs(self._min_conf - target_mc) >= 0.005:
                    self._min_conf = target_mc
                    self._send_line_unlocked(f"MINCONF:{target_mc:.2f}")
                if self._gate_open != initial_gate_open:
                    self._gate_open = initial_gate_open
                    self._send_line_unlocked("GATE:OPEN" if initial_gate_open else "GATE:CLOSE:0")
                return self._status_unlocked()

            self._stop_unlocked()
            self._use_mic = use_mic
            self._gate_open = initial_gate_open
            self._min_conf = target_mc
            self._error = None
            self._audio_level = 0
            self._hypothesis = ""
            self._ready_event.clear()

            ps_script = _build_ps_worker_script(
                parent_pid=os.getpid(),
                use_mic=use_mic,
                initial_gate_open=initial_gate_open,
                initial_min_conf=target_mc,
            )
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
            time.sleep(3.0)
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

    def set_gate(
        self,
        is_open: bool,
        tail_ms: int = 420,
        min_conf: float | None = None,
    ) -> dict[str, Any]:
        """Open or close walkie-talkie / hover / hands-free microphone gate (<1 ms stdin command)."""
        with self._lock:
            self._last_activity_ts = time.monotonic()
            if not self._is_alive_unlocked():
                needs_start = True
            else:
                needs_start = False
        if needs_start:
            st = self.start(use_mic=True, initial_gate_open=is_open, min_conf=min_conf)
            return st
        with self._lock:
            if min_conf is not None:
                clamped = _clamp_min_conf(min_conf)
                if abs(self._min_conf - clamped) >= 0.005:
                    self._min_conf = clamped
                    self._send_line_unlocked(f"MINCONF:{clamped:.2f}")
            self._gate_open = bool(is_open)
            if not is_open:
                self._hypothesis = ""
                self._audio_level = 0
            cmd = "GATE:OPEN" if is_open else f"GATE:CLOSE:{max(0, int(tail_ms))}"
            sent = self._send_line_unlocked(cmd)
            res = self._status_unlocked()
            res["gate_sent"] = sent
            return res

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
            "gate_open": self._gate_open,
            "min_conf": round(self._min_conf, 2),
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
