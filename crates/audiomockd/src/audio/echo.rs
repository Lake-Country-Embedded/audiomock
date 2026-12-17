//! A simulated acoustic echo path: what a guest's speaker output would sound
//! like by the time it reaches its own microphone.
//!
//! The path is a sum of delayed, attenuated copies of the input (a direct path
//! plus reflections), with optional soft saturation before it (a loudspeaker
//! driven hard) and optional white noise after it (mic self-noise, room tone).
//! Everything runs per sample on the real-time thread, so it allocates only
//! when the path is (re)configured.

use audiomock_proto::device::EchoTap;

/// One tap with its delay in frames and its linear gain.
#[derive(Debug, Clone, Copy, PartialEq)]
struct Tap {
    delay_frames: usize,
    gain: f32,
}

#[derive(Debug, Clone, PartialEq)]
pub struct EchoParams {
    pub taps: Vec<EchoTap>,
    pub drive_db: Option<f64>,
    pub noise_dbfs: Option<f64>,
}

pub struct EchoLine {
    channels: usize,
    sample_rate: u32,
    /// Fixed delay the ring between sink and source already adds; taps are
    /// shortened by this much so `delay_ms` is the total path delay.
    base_frames: usize,
    taps: Vec<Tap>,
    /// Interleaved circular history of input frames.
    history: Vec<f32>,
    /// Frame index the next input frame is written to.
    pos: usize,
    drive: Option<f32>,
    noise_amp: f32,
    rng: u64,
    params: EchoParams,
}

fn db_to_lin(db: f64) -> f32 {
    10f64.powf(db / 20.0) as f32
}

impl EchoLine {
    pub fn new(channels: usize, sample_rate: u32, base_frames: usize, params: EchoParams) -> Self {
        let mut line = Self {
            channels: channels.max(1),
            sample_rate,
            base_frames,
            taps: Vec::new(),
            history: Vec::new(),
            pos: 0,
            drive: None,
            noise_amp: 0.0,
            rng: 0x9e37_79b9_7f4a_7c15,
            params: params.clone(),
        };
        line.configure(params);
        line
    }

    /// Change the path in place. The history is kept where the longest delay
    /// allows, so a gain or reflection change does not drop audio already in
    /// flight; a change of the longest delay starts the history fresh.
    pub fn configure(&mut self, params: EchoParams) {
        self.taps = params
            .taps
            .iter()
            .map(|t| Tap {
                delay_frames: self.line_frames(t.delay_ms),
                gain: db_to_lin(t.gain_db),
            })
            .collect();
        let max_delay = self.taps.iter().map(|t| t.delay_frames).max().unwrap_or(0);
        let len = (max_delay + 1) * self.channels;
        if self.history.len() != len {
            self.history = vec![0.0; len];
            self.pos = 0;
        }
        self.drive = params.drive_db.map(db_to_lin);
        self.noise_amp = params
            .noise_dbfs
            // White noise peaks at sqrt(3) times its RMS.
            .map(|db| db_to_lin(db) * 3f32.sqrt())
            .unwrap_or(0.0);
        self.params = params;
    }

    pub fn params(&self) -> &EchoParams {
        &self.params
    }

    /// The shortest total delay a tap can have: the sink-to-source ring.
    pub fn base_delay_ms(&self) -> f64 {
        self.base_frames as f64 * 1000.0 / self.sample_rate as f64
    }

    fn line_frames(&self, delay_ms: f64) -> usize {
        let total = (delay_ms.max(0.0) * self.sample_rate as f64 / 1000.0).round() as usize;
        total.saturating_sub(self.base_frames)
    }

    /// Add the echo of `input` (interleaved sink audio) into `out`.
    pub fn process(&mut self, input: &[f32], out: &mut [f32]) {
        let ch = self.channels;
        let frames = (input.len().min(out.len())) / ch;
        let hist_frames = self.history.len() / ch;
        for f in 0..frames {
            for c in 0..ch {
                let mut x = input[f * ch + c];
                if let Some(g) = self.drive {
                    x = (x * g).tanh() / g;
                }
                self.history[self.pos * ch + c] = x;
            }
            for c in 0..ch {
                let mut y = 0.0;
                for t in &self.taps {
                    let idx = (self.pos + hist_frames - t.delay_frames) % hist_frames;
                    y += self.history[idx * ch + c] * t.gain;
                }
                if self.noise_amp > 0.0 {
                    y += (self.next_uniform() * 2.0 - 1.0) * self.noise_amp;
                }
                out[f * ch + c] += y;
            }
            self.pos = (self.pos + 1) % hist_frames;
        }
    }

    fn next_uniform(&mut self) -> f32 {
        let mut x = self.rng;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.rng = x;
        (x >> 40) as f32 / (1u64 << 24) as f32
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn params(taps: &[(f64, f64)]) -> EchoParams {
        EchoParams {
            taps: taps
                .iter()
                .map(|&(delay_ms, gain_db)| EchoTap { delay_ms, gain_db })
                .collect(),
            drive_db: None,
            noise_dbfs: None,
        }
    }

    /// Mono impulse in, response out, at 1 kHz so one frame is one ms.
    fn impulse_response(line: &mut EchoLine, frames: usize) -> Vec<f32> {
        let mut input = vec![0.0; frames];
        input[0] = 1.0;
        let mut out = vec![0.0; frames];
        line.process(&input, &mut out);
        out
    }

    #[test]
    fn taps_land_at_their_delay_less_the_base() {
        let mut line = EchoLine::new(1, 1000, 10, params(&[(30.0, -6.0), (55.0, -20.0)]));
        let out = impulse_response(&mut line, 60);
        assert!((out[20] - 0.501).abs() < 0.01, "first tap: {}", out[20]);
        assert!((out[45] - 0.1).abs() < 0.01, "second tap: {}", out[45]);
        let energy: f32 = out.iter().map(|v| v * v).sum();
        assert!((energy - (0.501f32.powi(2) + 0.01)).abs() < 0.01);
    }

    #[test]
    fn a_tap_shorter_than_the_base_is_immediate() {
        let mut line = EchoLine::new(1, 1000, 10, params(&[(4.0, 0.0)]));
        let out = impulse_response(&mut line, 5);
        assert_eq!(out[0], 1.0);
    }

    #[test]
    fn output_is_added_to_what_is_already_there() {
        let mut line = EchoLine::new(1, 1000, 0, params(&[(0.0, 0.0)]));
        let mut out = vec![0.25; 4];
        line.process(&[0.5; 4], &mut out);
        assert_eq!(out, vec![0.75; 4]);
    }

    #[test]
    fn channels_stay_separate() {
        let mut line = EchoLine::new(2, 1000, 0, params(&[(2.0, 0.0)]));
        let input = [1.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0];
        let mut out = vec![0.0; 8];
        line.process(&input, &mut out);
        assert_eq!(out, vec![0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, -1.0]);
    }

    #[test]
    fn history_carries_across_calls() {
        let mut line = EchoLine::new(1, 1000, 0, params(&[(3.0, 0.0)]));
        let mut out = vec![0.0; 2];
        line.process(&[1.0, 0.0], &mut out);
        let mut out = vec![0.0; 2];
        line.process(&[0.0, 0.0], &mut out);
        assert_eq!(out, vec![0.0, 1.0]);
    }

    #[test]
    fn a_gain_change_keeps_audio_in_flight() {
        let mut line = EchoLine::new(1, 1000, 0, params(&[(3.0, 0.0)]));
        let mut out = vec![0.0; 2];
        line.process(&[1.0, 0.0], &mut out);
        line.configure(params(&[(3.0, -6.0)]));
        let mut out = vec![0.0; 2];
        line.process(&[0.0, 0.0], &mut out);
        assert!((out[1] - 0.501).abs() < 0.01, "{out:?}");
    }

    #[test]
    fn drive_compresses_loud_input_only() {
        let p = EchoParams {
            drive_db: Some(12.0),
            ..params(&[(0.0, 0.0)])
        };
        let mut line = EchoLine::new(1, 1000, 0, p);
        let mut out = vec![0.0; 2];
        line.process(&[0.001, 0.9], &mut out);
        assert!(
            (out[0] - 0.001).abs() < 1e-5,
            "quiet input should pass: {}",
            out[0]
        );
        assert!(out[1] < 0.3, "loud input should saturate: {}", out[1]);
    }

    #[test]
    fn noise_has_the_requested_rms() {
        let p = EchoParams {
            noise_dbfs: Some(-40.0),
            ..params(&[])
        };
        let mut line = EchoLine::new(1, 48000, 0, p);
        let n = 48000;
        let mut out = vec![0.0; n];
        line.process(&vec![0.0; n], &mut out);
        let rms = (out.iter().map(|v| v * v).sum::<f32>() / n as f32).sqrt();
        let db = 20.0 * rms.log10();
        assert!((db + 40.0).abs() < 0.5, "noise at {db:.2} dBFS");
    }
}
