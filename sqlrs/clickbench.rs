use sqlrs::Database;

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let db = Database::new_on_csv();
    let mut args = std::env::args().skip(1);
    let path = args.next().expect("missing CSV path");
    let query = args.next().expect("missing SQL");
    db.create_csv_table("hits".to_string(), path)?;
    let batches = db.run(&query).await?;
    arrow::util::pretty::print_batches(&batches)?;
    Ok(())
}
