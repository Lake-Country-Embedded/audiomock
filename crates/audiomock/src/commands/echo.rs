use anyhow::Result;
use audiomock_proto::device::EchoTap;
use audiomock_proto::protocol::{Request, Response};

use crate::client::Client;

/// Parse `DELAY_MS:GAIN_DB`, e.g. `40:-12`.
pub fn parse_tap(s: &str) -> Result<EchoTap, String> {
    let (d, g) = s
        .split_once(':')
        .ok_or_else(|| format!("'{s}': expected DELAY_MS:GAIN_DB, e.g. 40:-12"))?;
    let delay_ms = d.trim().parse().map_err(|_| format!("'{d}': bad delay"))?;
    let gain_db = g.trim().parse().map_err(|_| format!("'{g}': bad gain"))?;
    Ok(EchoTap { delay_ms, gain_db })
}

pub async fn run(
    socket_path: &str,
    device: String,
    taps: Vec<EchoTap>,
    drive_db: Option<f64>,
    noise_dbfs: Option<f64>,
    off: bool,
    json_output: bool,
) -> Result<()> {
    let mut client = Client::connect(socket_path).await?;
    let request = if off {
        Request::EchoOff { device }
    } else {
        Request::Echo {
            device,
            taps: taps.clone(),
            drive_db,
            noise_dbfs,
        }
    };
    match client.send(&request).await? {
        Response::EchoSet { device, enabled } => {
            if json_output {
                println!(
                    "{}",
                    serde_json::json!({ "device": device, "echo": enabled })
                );
            } else if enabled {
                let desc: Vec<String> = taps
                    .iter()
                    .map(|t| format!("{} ms at {} dB", t.delay_ms, t.gain_db))
                    .collect();
                println!("Echo path on '{device}': {}", desc.join(", "));
                println!("Turn it off with: audiomock echo --off --device {device}");
            } else {
                println!("Echo path off on '{device}'.");
            }
        }
        Response::Error { message } => {
            eprintln!("Error: {message}");
            std::process::exit(1);
        }
        _ => {
            eprintln!("Unexpected response");
            std::process::exit(1);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_delay_and_gain() {
        assert_eq!(
            parse_tap("40:-12").unwrap(),
            EchoTap {
                delay_ms: 40.0,
                gain_db: -12.0
            }
        );
        assert!(parse_tap("40").is_err());
        assert!(parse_tap("x:-3").is_err());
    }
}
