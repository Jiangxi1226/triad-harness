use pi_codes::{PiCliBuilder, PiEvent, PiRpcClient, RpcCommand};
use serde_json::json;

#[tokio::main]
async fn main() -> pi_codes::Result<()> {
    // 1) 类型化解析 pi JSON 事件（已知 + 未知事件均不报错）
    let known = PiEvent::from_value(json!({"type": "agent_start"})).unwrap();
    assert_eq!(known.event_type(), "agent_start");
    let unknown = PiEvent::from_value(json!({"type": "future_event", "x": 1})).unwrap();
    assert_eq!(unknown.event_type(), "future_event");
    println!("EVENT_DECODE_OK known={} unknown={}", known.event_type(), unknown.event_type());

    // 2) 真实启动 pi --mode rpc，读取状态并跑一次 bash 往返
    let ws = std::env::var("ARENA_RUST_WS").expect("missing ARENA_RUST_WS");
    let mut client = PiRpcClient::spawn(
        PiCliBuilder::new()
            .no_session(true)
            .offline(true)
            .model("mock/mock-pi")
            .working_directory(ws),
    )
    .await?;

    let state = client.request_ok(RpcCommand::GetState { id: None }).await?;
    if !state.success {
        eprintln!("get_state failed: {:?}", state.error);
        std::process::exit(2);
    }
    println!("STATE_OK {:?}", state.data);

    let bash = client
        .request_ok(RpcCommand::Bash {
            id: None,
            command: "echo RUST_RPC_OK".into(),
        })
        .await?;
    if !bash.success {
        eprintln!("bash failed: {:?}", bash.error);
        std::process::exit(3);
    }
    println!("BASH_OK {:?}", bash.data);

    client.shutdown().await?;
    println!("RUST_PROBE_DONE");
    Ok(())
}
