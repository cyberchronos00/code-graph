resource "aws_db_instance" "main" {
  engine   = "postgres"
  address  = "db.tf.example"
  username = "shop"
  password = "tf-fixture-pw"
}

resource "aws_s3_bucket" "assets" {
  bucket = "shop-assets-tf"
}
