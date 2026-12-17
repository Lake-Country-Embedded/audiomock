use serde::{Deserialize, Serialize};

use crate::audio::{AudioFormat, WaveformKind};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeviceInfo {
    pub name: String,
    pub source_description: String,
    pub sink_description: String,
    pub format: AudioFormat,
    /// The source job if any, else the sink job. Kept for older clients; it
    /// hides a sink recording while the source is busy.
    pub active_job: Option<ActiveJob>,
    /// What the source (audio fed to the peer) is doing.
    #[serde(default)]
    pub source_job: Option<ActiveJob>,
    /// What the sink (audio captured from the peer) is doing.
    #[serde(default)]
    pub sink_job: Option<ActiveJob>,
    /// The simulated echo path, when one is on. It runs alongside any job.
    #[serde(default)]
    pub echo: Option<EchoInfo>,
}

/// One copy of the sink audio in the echo path.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct EchoTap {
    /// Total delay from sink to source, in ms.
    pub delay_ms: f64,
    /// Gain of this copy, in dB.
    pub gain_db: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EchoInfo {
    pub taps: Vec<EchoTap>,
    /// Soft-saturation drive applied before the taps, in dB.
    pub drive_db: Option<f64>,
    /// White noise added to the source, in dBFS RMS.
    pub noise_dbfs: Option<f64>,
    /// Shortest delay a tap can have; shorter taps are played at this delay.
    pub base_delay_ms: f64,
    /// Source cycles that found less sink audio than they needed. Nonzero
    /// means the echo delay was not steady.
    pub underruns: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum ActiveJob {
    Tone {
        waveform: WaveformKind,
        frequency: f64,
        volume: f32,
    },
    Playback {
        file_path: String,
        looping: bool,
        volume: f32,
    },
    Recording {
        file_path: String,
    },
    Streaming {
        direction: StreamDirection,
    },
    /// Sink audio routed back into the source inside the daemon, so a guest
    /// hears its own output without creating a cycle in the PipeWire graph.
    Loopback,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum StreamDirection {
    In,
    Out,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn device_info_without_split_jobs_still_decodes() {
        let raw = r#"{"name":"d","source_description":"s","sink_description":"k",
            "format":{"sample_rate":48000,"channels":2,"sample_format":"F32LE"},
            "active_job":"Loopback"}"#;
        let info: DeviceInfo = serde_json::from_str(raw).unwrap();
        assert!(matches!(info.active_job, Some(ActiveJob::Loopback)));
        assert!(info.source_job.is_none() && info.sink_job.is_none());
    }
}
