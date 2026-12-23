fn main() {
    println!("cargo:rerun-if-changed=manager.rc");
    println!("cargo:rerun-if-changed=../media_categorizer/assets/app.ico");
    println!("cargo:rerun-if-changed=tab-icons");
    embed_resource::compile_for("manager.rc", ["MediaCategorizer"], embed_resource::NONE)
        .manifest_required()
        .expect("Windows SDK resources");
}
