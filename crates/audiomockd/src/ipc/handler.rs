use std::sync::Arc;

use audiomock_proto::audio::OutputFormat;
use audiomock_proto::protocol::{Request, Response};
use tokio::sync::Mutex;

use crate::daemon::DaemonState;
use crate::pipewire::PwCommand;

pub async fn handle_request(
    state: &Arc<Mutex<DaemonState>>,
    request: Request,
) -> Response {
    let st = state.lock().await;

    match request {
        Request::Status => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::ListDevices { reply: tx }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(devices) => Response::Status {
                    version: env!("CARGO_PKG_VERSION").to_string(),
                    uptime_secs: state.lock().await.start_time.elapsed().as_secs_f64(),
                    devices,
                },
                Err(e) => Response::Error {
                    message: format!("Failed to get device list: {e}"),
                },
            }
        }

        Request::DevicesList => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::ListDevices { reply: tx }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(devices) => Response::DevicesList { devices },
                Err(e) => Response::Error {
                    message: format!("Failed to get device list: {e}"),
                },
            }
        }

        Request::DevicesCreate {
            name,
            source_description,
            sink_description,
            autoconnect,
        } => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            let source_desc = source_description.unwrap_or_else(|| format!("{name} Source"));
            let sink_desc = sink_description.unwrap_or_else(|| format!("{name} Sink"));
            if let Err(e) = st.pw_handle.send(PwCommand::CreateDevice {
                name: name.clone(),
                source_description: source_desc,
                sink_description: sink_desc,
                autoconnect,
                reply: tx,
            }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(Ok(())) => Response::DeviceCreated { name },
                Ok(Err(e)) => Response::Error { message: e },
                Err(e) => Response::Error {
                    message: format!("Channel error: {e}"),
                },
            }
        }

        Request::DevicesDestroy { name } => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::DestroyDevice {
                name: name.clone(),
                reply: tx,
            }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(Ok(())) => Response::DeviceDestroyed { name },
                Ok(Err(e)) => Response::Error { message: e },
                Err(e) => Response::Error {
                    message: format!("Channel error: {e}"),
                },
            }
        }

        Request::Generate {
            device,
            waveform,
            frequency,
            volume,
            duration_secs,
            continuous: _,
        } => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::StartTone {
                device: device.clone(),
                waveform,
                frequency,
                volume,
                duration_secs,
                reply: tx,
            }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(Ok(())) => Response::GenerateStarted { device },
                Ok(Err(e)) => Response::Error { message: e },
                Err(e) => Response::Error {
                    message: format!("Channel error: {e}"),
                },
            }
        }

        Request::Play {
            device,
            file_path,
            loop_count,
            volume,
        } => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::PlayFile {
                device: device.clone(),
                file_path,
                loop_count,
                volume,
                reply: tx,
            }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(Ok(())) => Response::PlayStarted { device },
                Ok(Err(e)) => Response::Error { message: e },
                Err(e) => Response::Error {
                    message: format!("Channel error: {e}"),
                },
            }
        }

        Request::Record {
            device,
            file_path,
            format,
            duration_secs,
            sample_rate,
            channels,
        } => {
            let out_format = format
                .or_else(|| {
                    std::path::Path::new(&file_path)
                        .extension()
                        .and_then(|e| e.to_str())
                        .and_then(OutputFormat::from_extension)
                })
                .unwrap_or(OutputFormat::Wav);
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::StartRecord {
                device: device.clone(),
                file_path,
                out_format,
                duration_secs,
                sample_rate,
                channels,
                reply: tx,
            }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(Ok(())) => Response::RecordStarted { device },
                Ok(Err(e)) => Response::Error { message: e },
                Err(e) => Response::Error {
                    message: format!("Channel error: {e}"),
                },
            }
        }

        Request::StreamStart {
            device,
            direction,
            sample_rate: _,
            channels: _,
            sample_format: _,
        } => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::StartStream {
                device: device.clone(),
                direction,
                reply: tx,
            }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(Ok(ring_buffer)) => {
                    // Create a data socket for the CLI to connect to
                    let xdg = std::env::var("XDG_RUNTIME_DIR")
                        .unwrap_or_else(|_| "/tmp".to_string());
                    let data_socket_path = format!(
                        "{xdg}/audiomockd-stream-{device}-{}.sock",
                        std::process::id()
                    );
                    let _ = std::fs::remove_file(&data_socket_path);

                    let path_clone = data_socket_path.clone();
                    let dir = direction;

                    // Spawn a task to bridge the data socket and the ring buffer
                    tokio::spawn(async move {
                        if let Err(e) =
                            crate::ipc::stream_bridge::run(&path_clone, ring_buffer, dir).await
                        {
                            tracing::error!("Stream bridge error: {e}");
                        }
                        let _ = std::fs::remove_file(&path_clone);
                    });

                    // Give the listener a moment to bind
                    tokio::time::sleep(std::time::Duration::from_millis(50)).await;

                    Response::StreamStarted {
                        data_socket: data_socket_path,
                    }
                }
                Ok(Err(e)) => Response::Error { message: e },
                Err(e) => Response::Error {
                    message: format!("Channel error: {e}"),
                },
            }
        }

        Request::Loopback { device } => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::StartLoopback {
                device: device.clone(),
                reply: tx,
            }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(Ok(())) => Response::LoopbackStarted { device },
                Ok(Err(e)) => Response::Error { message: e },
                Err(e) => Response::Error {
                    message: format!("Channel error: {e}"),
                },
            }
        }

        Request::Echo {
            device,
            taps,
            drive_db,
            noise_dbfs,
        } => {
            if let Some(t) = taps
                .iter()
                .find(|t| !(0.0..=500.0).contains(&t.delay_ms) || !t.gain_db.is_finite())
            {
                return Response::Error {
                    message: format!(
                        "echo tap {} ms / {} dB out of range: delay must be 0-500 ms",
                        t.delay_ms, t.gain_db
                    ),
                };
            }
            if taps.is_empty() && noise_dbfs.is_none() {
                return Response::Error {
                    message: "echo needs at least one tap or a noise level".to_string(),
                };
            }
            let params = crate::audio::echo::EchoParams {
                taps,
                drive_db,
                noise_dbfs,
            };
            set_echo(st, device, Some(params)).await
        }

        Request::EchoOff { device } => set_echo(st, device, None).await,

        Request::Link {
            device,
            pattern,
            exclusive,
        } => {
            let pattern = pattern.unwrap_or_else(|| st.default_link_pattern());
            drop(st);
            let dev = device.clone();
            // Shells out to pw-link, so keep it off the async reactor.
            let result = tokio::task::spawn_blocking(move || {
                crate::linker::link_device(&dev, &pattern, exclusive)
            })
            .await;
            match result {
                Ok(Ok(r)) => Response::Linked {
                    device,
                    created: r.created,
                    removed: r.removed,
                },
                Ok(Err(e)) => Response::Error {
                    message: e.to_string(),
                },
                Err(e) => Response::Error {
                    message: format!("Join error: {e}"),
                },
            }
        }

        Request::Unlink { device } => {
            drop(st);
            let dev = device.clone();
            let result =
                tokio::task::spawn_blocking(move || crate::linker::unlink_device(&dev)).await;
            match result {
                Ok(Ok(r)) => Response::Linked {
                    device,
                    created: 0,
                    removed: r.removed,
                },
                Ok(Err(e)) => Response::Error {
                    message: e.to_string(),
                },
                Err(e) => Response::Error {
                    message: format!("Join error: {e}"),
                },
            }
        }

        Request::Stop { device } => {
            let (tx, rx) = tokio::sync::oneshot::channel();
            if let Err(e) = st.pw_handle.send(PwCommand::StopJob {
                device: device.clone(),
                reply: tx,
            }) {
                return Response::Error {
                    message: format!("Failed to send command: {e}"),
                };
            }
            drop(st);
            match rx.await {
                Ok(Ok(())) => Response::Stopped { device },
                Ok(Err(e)) => Response::Error { message: e },
                Err(e) => Response::Error {
                    message: format!("Channel error: {e}"),
                },
            }
        }
    }
}

async fn set_echo(
    st: tokio::sync::MutexGuard<'_, DaemonState>,
    device: String,
    params: Option<crate::audio::echo::EchoParams>,
) -> Response {
    let enabled = params.is_some();
    let (tx, rx) = tokio::sync::oneshot::channel();
    if let Err(e) = st.pw_handle.send(PwCommand::SetEcho {
        device: device.clone(),
        params,
        reply: tx,
    }) {
        return Response::Error {
            message: format!("Failed to send command: {e}"),
        };
    }
    drop(st);
    match rx.await {
        Ok(Ok(())) => Response::EchoSet { device, enabled },
        Ok(Err(e)) => Response::Error { message: e },
        Err(e) => Response::Error {
            message: format!("Channel error: {e}"),
        },
    }
}
