$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    if ($request.action -eq 'voices') {
        $voices = @($synth.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object {
            @{ name = $_.VoiceInfo.Name; language = $_.VoiceInfo.Culture.Name; label = $_.VoiceInfo.Name }
        })
        ConvertTo-Json -InputObject $voices -Compress
    } elseif ($request.action -eq 'synthesize') {
        $synth.SelectVoice([string]$request.voice)
        $synth.Rate = [int]$request.rate
        $synth.Volume = 80
        $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(48000,
            [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
            [System.Speech.AudioFormat.AudioChannel]::Mono)
        $synth.SetOutputToWaveFile([string]$request.path, $format)
        $synth.Speak([string]$request.text)
        $synth.SetOutputToNull()
    } else { throw 'Unknown speech action' }
} finally { $synth.Dispose() }
