import json
import os
import subprocess
import zipfile
import platform
import shutil
import re
from pathlib import Path
import requests
import msal
import sys
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QVBoxLayout, QHBoxLayout, QWidget, QPushButton, QTextEdit, QLabel,
    QLineEdit, QComboBox, QSpinBox, QMessageBox, QDialog, QListWidget, QListWidgetItem, QFileDialog,
    QGroupBox, QCheckBox, QScrollArea, QFrame, QInputDialog
)
from PySide6.QtCore import QThread, Signal, QProcess, QTimer
from PySide6.QtGui import QFont, QPalette

# --- 配置 ---
CLIENT_ID = "YOUR_MICROSOFT_APP_CLIENT_ID"  # 使用你的 Azure 应用 ID 替换，或留空使用官方 ID
REDIRECT_URI = "http://localhost:43013/"
MINECRAFT_CLIENT_ID = "00000000402b5328"
LAUNCHER_NAME = "EnhancedPythonLauncher"
LAUNCHER_VERSION = "2.0.0"
# --- 配置结束 ---

# 全局主启动器逻辑实例
global_launcher_instance = None


class MinecraftLauncherLogic:
    """ 启动器的核心逻辑，与GUI分离。处理身份验证、版本管理、下载和启动游戏。 """
    def __init__(self):
        self.mc_dir = Path.home() / ".minecraft_py_enhanced"
        self.access_token = None
        self.profile = None
        self.selected_version = None
        self.selected_instance = "default"  # 默认实例名
        self.instances_dir = self.mc_dir / "instances"
        self.authentication_database = {}
        self.settings_file = self.mc_dir / "launcher_settings.json"
        self.load_settings()
        self.load_authentication()

    def load_authentication(self):
        """加载现有的身份验证数据。"""
        auth_file = self.mc_dir / "launcher_profiles.json"
        if auth_file.exists():
            try:
                with open(auth_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.authentication_database = data.get("authenticationDatabase", {})
            except Exception as e:
                print(f"警告: 无法加载身份验证数据: {e}")

    def load_settings(self):
        """加载持久化设置。"""
        if self.settings_file.exists():
            try:
                with open(self.settings_file, 'r', encoding='utf-8') as f:
                    settings = json.load(f)
                self.selected_instance = settings.get("selectedInstance", "default")
            except Exception as e:
                print(f"警告: 无法加载设置: {e}")

    def save_settings(self):
        """保存持久化设置。"""
        self.mc_dir.mkdir(parents=True, exist_ok=True)
        settings = {
            "selectedInstance": self.selected_instance
        }
        with open(self.settings_file, 'w', encoding='utf-8') as f:
            json.dump(settings, f, indent=4)

    def authenticate_microsoft(self):
        # Authority and scope setup
        authority_url = "https://login.microsoftonline.com/consumers"
        scope = [
            f"https://api.minecraftservices.com/{s}"
            for s in ["authentication/login_with_xbox", "minecraft/profile"]
        ] + ["XboxLive.signin"]

        app = msal.PublicClientApplication(
            client_id=MINECRAFT_CLIENT_ID,
            authority=authority_url,
        )

        # 尝试静默认证
        accounts = app.get_accounts()
        if accounts:
            result = app.acquire_token_silent(scopes=scope, account=accounts[0])
            if result and "access_token" in result:
                self.access_token = result["access_token"]
                print("通过微软账户静默登录。")
                return self._get_minecraft_profile()

        # 初始化设备流
        try:
            flow = app.initiate_device_flow(scopes=scope)
            if "user_code" not in flow:
                raise Exception("无法启动设备流")
            print("\n--- 需要微软登录 ---")
            print(f"1. 访问: {flow['verification_uri']}")
            print(f"2. 输入代码: {flow['user_code']}")
            print("3. 在浏览器中登录后，按回车键继续。")
            input("--- 按回车键继续 ---")

            result = app.acquire_token_by_device_flow(flow)
            if "access_token" in result:
                self.access_token = result["access_token"]
                user_id = result.get("id_token_claims", {}).get("oid", "unknown_user")
                username = result.get("id_token_claims", {}).get("preferred_username", "Unknown")

                self.authentication_database[user_id] = {
                    "accessToken": result["access_token"],
                    "clientToken": result.get("client_id", MINECRAFT_CLIENT_ID),
                    "selectedProfile": {
                        "id": user_id,
                        "name": username
                    },
                    "userType": "msa",
                }
                self._save_authentication()
                print(f"成功以 {username} (ID: {user_id}) 身份登录。")
                return self._get_minecraft_profile()
            else:
                print("身份验证失败:", result.get("error_description"))
                return False
        except Exception as e:
            print(f"身份验证错误: {e}")
            return False

    def authenticate_offline(self, username):
        """模拟离线登录。"""
        if not username.strip():
            print("离线模式用户名不能为空。")
            return False

        # 为离线玩家生成一个伪 UUID
        import uuid
        user_uuid = str(uuid.uuid3(uuid.NAMESPACE_DNS, username)).replace("-", "")

        # 存储到内存数据库（或根据需要保存到文件）
        self.authentication_database[user_uuid] = {
            "selectedProfile": {
                "id": user_uuid,
                "name": username
            },
            "userType": "legacy", # 或者对于旧账户使用 "mojang"
        }
        self.profile = {"id": user_uuid, "name": username}
        print(f"离线登录成功，用户名为 '{username}' (UUID: {user_uuid})。")
        return True

    def _save_authentication(self):
        """保存身份验证数据。"""
        auth_file = self.mc_dir / "launcher_profiles.json"
        data = {"authenticationDatabase": self.authentication_database}
        self.mc_dir.mkdir(parents=True, exist_ok=True)
        with open(auth_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4)

    def _get_minecraft_profile(self):
        headers = {"Authorization": f"Bearer {self.access_token}"}
        response = requests.get("https://api.minecraftservices.com/minecraft/profile", headers=headers)
        if response.status_code == 200:
            profile_data = response.json()
            if profile_data.get("id"):
                self.profile = profile_data
                print(f"Minecraft 档案已加载: {profile_data['name']} ({profile_data['id']})")
                return True
            else:
                print("此微软账户未找到 Minecraft 档案。")
                return False
        else:
            print(f"获取 Minecraft 档案失败: {response.status_code} - {response.text}")
            return False

    def get_version_manifest(self):
        url = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
        response = requests.get(url)
        if response.status_code == 200:
            return response.json()
        else:
            raise Exception(f"下载版本清单失败: {response.status_code}")

    def get_available_versions(self):
        """获取已安装和可用远程版本的列表。"""
        local_versions = []
        versions_dir = self.mc_dir / "versions"
        if versions_dir.exists():
            for item in versions_dir.iterdir():
                if item.is_dir():
                    local_versions.append(item.name)

        remote_manifest = self.get_version_manifest()
        remote_versions = [v["id"] for v in remote_manifest["versions"]]

        # 合并并去重，优先显示本地版本
        all_versions = sorted(list(set(local_versions + remote_versions)), reverse=True)
        return all_versions

    def parse_version_json(self, version_id):
        version_json_path = self.mc_dir / "versions" / version_id / f"{version_id}.json"
        if not version_json_path.exists():
            manifest = self.get_version_manifest()
            version_url = next((v["url"] for v in manifest["versions"] if v["id"] == version_id), None)
            if not version_url:
                raise ValueError(f"版本 {version_id} 在清单中未找到。")

            response = requests.get(version_url)
            version_json_path.parent.mkdir(parents=True, exist_ok=True)
            with open(version_json_path, 'wb') as f:
                f.write(response.content)

        with open(version_json_path, 'r', encoding='utf-8') as f:
            return json.load(f)

    def download_libraries(self, version_data):
        libraries_dir = self.mc_dir / "libraries"
        libraries_dir.mkdir(parents=True, exist_ok=True)

        for lib_info in version_data.get("libraries", []):
            # 检查当前操作系统的规则（简化版）
            allowed = True
            if "rules" in lib_info:
                allowed = False
                for rule in lib_info["rules"]:
                    action = rule["action"]
                    if "os" in rule:
                        os_name = rule["os"].get("name")
                        if os_name == platform.system().lower():
                            allowed = (action == "allow")
                            break
                    else: # 没有操作系统规则，应用动作
                        allowed = (action == "allow")

            if not allowed:
                continue # 根据规则跳过此库

            name_parts = lib_info["name"].split(":")
            artifact_name = name_parts[0].replace(".", "/") + "/" + name_parts[1] + "/" + name_parts[2]

            # 处理分类器 (natives)
            classifier = lib_info.get("natives", {}).get(platform.system().lower())
            if classifier:
                classifier_resolved = classifier.replace("${arch}", "64" if platform.architecture()[0] == "64bit" else "32") # 基本架构处理
                artifact_filename = f"{name_parts[1]}-{name_parts[2]}-{classifier_resolved}.jar"
                artifact_name += f"/{name_parts[1]}-{name_parts[2]}-{classifier_resolved}.jar"
            else:
                artifact_name += f"/{name_parts[1]}-{name_parts[2]}.jar"

            library_path = libraries_dir / artifact_name
            library_path.parent.mkdir(parents=True, exist_ok=True)

            if not library_path.exists():
                download_url = lib_info["downloads"]["artifact"]["url"]
                print(f"正在下载库: {lib_info['name']}")
                response = requests.get(download_url)
                if response.status_code == 200:
                    with open(library_path, 'wb') as f:
                        f.write(response.content)
                    print(f"已下载: {library_path.name}")
                else:
                    print(f"下载库 {lib_info['name']} 失败: {response.status_code}")
            else:
                print(f"库已存在: {library_path.name}")

    def download_natives(self, version_data):
        natives_dir = self.mc_dir / "versions" / version_data["id"] / "natives"
        natives_dir.mkdir(parents=True, exist_ok=True)

        os_name = platform.system().lower()
        if os_name == "windows":
            natives_classifier = "natives-windows"
        elif os_name == "linux":
            natives_classifier = "natives-linux"
        elif os_name == "darwin":
            natives_classifier = "natives-osx"
        else:
            raise OSError(f"不支持的操作系统: {os_name}")

        for lib_info in version_data.get("libraries", []):
            if "natives" in lib_info and natives_classifier in lib_info["natives"]:
                # 也检查 natives 的规则
                allowed = True
                if "rules" in lib_info:
                    allowed = False
                    for rule in lib_info["rules"]:
                        action = rule["action"]
                        if "os" in rule:
                            os_name_rule = rule["os"].get("name")
                            if os_name_rule == platform.system().lower():
                                allowed = (action == "allow")
                                break
                        else:
                            allowed = (action == "allow")

                if not allowed:
                    continue

                artifact_info = lib_info["downloads"]["classifiers"][natives_classifier]
                download_url = artifact_info["url"]
                filename = artifact_info["path"].split("/")[-1]
                natives_archive_path = natives_dir / filename

                if not natives_archive_path.exists():
                    print(f"正在下载原生库: {filename}")
                    response = requests.get(download_url)
                    if response.status_code == 200:
                        with open(natives_archive_path, 'wb') as f:
                            f.write(response.content)
                        print(f"已下载原生库归档: {filename}")
                    else:
                        print(f"下载原生库 {filename} 失败: {response.status_code}")
                        continue # 如果下载失败，则跳过解压

                # 解压 natives
                print(f"正在解压原生库: {filename}")
                with zipfile.ZipFile(natives_archive_path, 'r') as zip_ref:
                    zip_ref.extractall(natives_dir)
                print(f"已从 {filename} 中解压原生库")

    def build_classpath(self, version_data):
        cp_elements = []
        libraries_dir = self.mc_dir / "libraries"

        # 添加主客户端 JAR
        client_jar = self.mc_dir / "versions" / version_data["id"] / f"{version_data['id']}.jar"
        cp_elements.append(str(client_jar))

        # 添加所有库 JAR
        for lib_info in version_data.get("libraries", []):
            # 这里再次检查规则，以防万一
            allowed = True
            if "rules" in lib_info:
                allowed = False
                for rule in lib_info["rules"]:
                    action = rule["action"]
                    if "os" in rule:
                        os_name = rule["os"].get("name")
                        if os_name == platform.system().lower():
                            allowed = (action == "allow")
                            break
                    else:
                        allowed = (action == "allow")

            if not allowed:
                continue

            name_parts = lib_info["name"].split(":")
            artifact_name = name_parts[0].replace(".", "/") + "/" + name_parts[1] + "/" + name_parts[2]

            classifier = lib_info.get("natives", {}).get(platform.system().lower())
            if classifier:
                classifier_resolved = classifier.replace("${arch}", "64" if platform.architecture()[0] == "64bit" else "32")
                artifact_name += f"/{name_parts[1]}-{name_parts[2]}-{classifier_resolved}.jar"
            else:
                artifact_name += f"/{name_parts[1]}-{name_parts[2]}.jar"

            library_path = libraries_dir / artifact_name
            if library_path.exists():
                cp_elements.append(str(library_path))
            else:
                print(f"警告: 库文件未找到，已跳过: {library_path}")

        delimiter = ";" if platform.system() == "Windows" else ":"
        return delimiter.join(cp_elements)

    def get_instance_path(self):
        """获取所选实例的游戏目录路径。"""
        return self.instances_dir / self.selected_instance

    def get_instance_options_path(self):
        """获取所选实例的 options.txt 路径。"""
        return self.get_instance_path() / "options.txt"

    def get_instance_mods_path(self):
        """获取所选实例的 mods 目录路径。"""
        return self.get_instance_path() / "mods"

    def get_instance_resourcepacks_path(self):
        """获取所选实例的 resourcepacks 目录路径。"""
        return self.get_instance_path() / "resourcepacks"

    def create_instance(self, name):
        """创建一个新的实例文件夹。"""
        instance_path = self.get_instance_path()
        if instance_path.exists():
            print(f"实例 '{name}' 已存在。")
            return False
        instance_path.mkdir(parents=True, exist_ok=True)
        # 创建子目录
        (instance_path / "mods").mkdir(exist_ok=True)
        (instance_path / "resourcepacks").mkdir(exist_ok=True)
        # 可选地在此处复制默认存档/世界
        print(f"已创建实例: {name} 位于 {instance_path}")
        return True

    def delete_instance(self, name):
        """删除一个实例文件夹。"""
        instance_path = self.instances_dir / name
        if instance_path.exists():
            try:
                shutil.rmtree(instance_path)
                print(f"已删除实例: {name}")
                if self.selected_instance == name:
                    self.selected_instance = "default" # 回退到默认实例
                    self.save_settings()
                return True
            except OSError as e:
                print(f"删除实例 {name} 时出错: {e}")
                return False
        else:
            print(f"实例 '{name}' 不存在。")
            return False

    def get_installed_mods(self):
        """列出当前实例中已安装的模组文件。"""
        mods_path = self.get_instance_mods_path()
        mods_path.mkdir(exist_ok=True) # 确保目录存在
        mods = []
        for file in mods_path.iterdir():
            if file.suffix.lower() == '.jar':
                mods.append(file.name)
        return sorted(mods)

    def add_mod(self, mod_file_path):
        """将模组文件复制到当前实例的 mods 文件夹。"""
        mod_file = Path(mod_file_path)
        if not mod_file.exists():
            print(f"模组文件不存在: {mod_file_path}")
            return False

        mods_dir = self.get_instance_mods_path()
        mods_dir.mkdir(parents=True, exist_ok=True)
        target_path = mods_dir / mod_file.name

        if target_path.exists():
            print(f"模组 {mod_file.name} 已存在于实例中。")
            return False

        try:
            shutil.copy2(mod_file, target_path)
            print(f"已添加模组: {mod_file.name}")
            return True
        except Exception as e:
            print(f"添加模组 {mod_file.name} 时出错: {e}")
            return False

    def remove_mod(self, mod_name):
        """从当前实例的 mods 文件夹中移除模组文件。"""
        mod_file = self.get_instance_mods_path() / mod_name
        if mod_file.exists():
            try:
                mod_file.unlink() # 删除文件
                print(f"已移除模组: {mod_name}")
                return True
            except Exception as e:
                print(f"移除模组 {mod_name} 时出错: {e}")
                return False
        else:
            print(f"模组文件不存在: {mod_name}")
            return False

    def get_installed_resourcepacks(self):
        """列出当前实例中已安装的资源包文件。"""
        rp_path = self.get_instance_resourcepacks_path()
        rp_path.mkdir(exist_ok=True)
        rps = []
        for file in rp_path.iterdir():
            if file.suffix.lower() in ['.zip', '.jar']: # 资源包通常是 zip 文件
                rps.append(file.name)
        return sorted(rps)

    def add_resourcepack(self, rp_file_path):
        """将资源包文件复制到当前实例的 resourcepacks 文件夹。"""
        rp_file = Path(rp_file_path)
        if not rp_file.exists():
            print(f"资源包文件不存在: {rp_file_path}")
            return False

        rp_dir = self.get_instance_resourcepacks_path()
        rp_dir.mkdir(parents=True, exist_ok=True)
        target_path = rp_dir / rp_file.name

        if target_path.exists():
            print(f"资源包 {rp_file.name} 已存在于实例中。")
            return False

        try:
            shutil.copy2(rp_file, target_path)
            print(f"已添加资源包: {rp_file.name}")
            return True
        except Exception as e:
            print(f"添加资源包 {rp_file.name} 时出错: {e}")
            return False

    def remove_resourcepack(self, rp_name):
        """从当前实例的 resourcepacks 文件夹中移除资源包文件。"""
        rp_file = self.get_instance_resourcepacks_path() / rp_name
        if rp_file.exists():
            try:
                rp_file.unlink() # 删除文件
                print(f"已移除资源包: {rp_name}")
                return True
            except Exception as e:
                print(f"移除资源包 {rp_name} 时出错: {e}")
                return False
        else:
            print(f"资源包文件不存在: {rp_name}")
            return False

    def read_options(self):
        """读取 options.txt 文件并返回字典。"""
        opts_file = self.get_instance_options_path()
        options_dict = {}
        if opts_file.exists():
            with open(opts_file, 'r', encoding='utf-8') as f:
                content = f.read()
            # 使用简单的正则表达式匹配 key:value 对 (options.txt 格式)
            matches = re.findall(r'^(\w+):(.*)$', content, re.MULTILINE)
            for key, value in matches:
                options_dict[key] = value
        return options_dict

    def write_options(self, options_dict):
        """将字典写回 options.txt 文件。"""
        opts_file = self.get_instance_options_path()
        instance_dir = opts_file.parent
        instance_dir.mkdir(parents=True, exist_ok=True) # 确保目录存在
        lines = []
        for key, value in options_dict.items():
            lines.append(f"{key}:{value}")
        with open(opts_file, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
        print(f"已将选项写入: {opts_file}")

    def launch_game(self, version_id, max_memory=4096, min_memory=1024, custom_jvm_args=""):
        """使用增强参数启动 Minecraft 游戏。"""
        if not self.profile:
            print("错误: 未进行身份验证。请先登录。")
            return

        print(f"正在为实例 '{self.selected_instance}' 启动版本 '{version_id}'...")
        try:
            version_data = self.parse_version_json(version_id)
            self.download_libraries(version_data)
            self.download_natives(version_data)
        except Exception as e:
            print(f"准备游戏文件时出错: {e}")
            return

        classpath = self.build_classpath(version_data)
        if not classpath:
            print("错误: 构建类路径失败。")
            return

        # 确定 Java 路径
        java_executable = "java"
        main_class = version_data["mainClass"]
        args_list = version_data.get("arguments", {}).get("game", [])
        jvm_args_list = version_data.get("arguments", {}).get("jvm", [])

        # --- 处理游戏参数 ---
        mc_args = [
            "--username", self.profile["name"],
            "--version", version_id,
            "--gameDir", str(self.get_instance_path()), # 使用实例特定的游戏目录
            "--assetsDir", str(self.mc_dir / "assets"),
            "--assetIndex", version_data["assetIndex"]["id"],
            "--uuid", self.profile["id"],
            "--accessToken", self.access_token or "offline_token", # 如果没有访问令牌则使用离线令牌
            "--userType", self.profile.get("userType", "legacy"), # 使用实际的用户类型（如果可用）
            "--versionType", f"{LAUNCHER_NAME}:{LAUNCHER_VERSION}"
        ]

        # --- 处理 JVM 参数 ---
        processed_jvm_args = []
        for arg in jvm_args_list:
            if isinstance(arg, dict): # 处理 JVM 参数中的规则
                allowed = True
                if "rules" in arg:
                    allowed = False
                    for rule in arg.get("rules", []):
                        action = rule["action"]
                        if "os" in rule:
                            os_name = rule["os"].get("name")
                            if os_name == platform.system().lower():
                                allowed = (action == "allow")
                                break
                        else:
                            allowed = (action == "allow")
                if allowed:
                    processed_jvm_args.extend(arg["value"])
            else:
                processed_jvm_args.append(arg)

        # 替换 JVM 参数中的占位符
        final_jvm_args = []
        for arg in processed_jvm_args:
            arg = arg.replace("${natives_directory}", str(self.mc_dir / "versions" / version_id / "natives"))
            arg = arg.replace("${launcher_name}", LAUNCHER_NAME)
            arg = arg.replace("${launcher_version}", LAUNCHER_VERSION)
            arg = arg.replace("${classpath}", classpath)
            arg = arg.replace("${library_directory}", str(self.mc_dir / "libraries"))
            # 处理 ${version_name} 占位符（如果存在）
            arg = arg.replace("${version_name}", version_id)
            # 跳过默认的内存参数，我们单独处理它们
            if arg.startswith("-Xmx") or arg.startswith("-Xms"):
                continue
            final_jvm_args.append(arg)

        # 添加自定义 JVM 参数
        if custom_jvm_args.strip():
            final_jvm_args.extend(custom_jvm_args.split())

        # 构建最终命令
        cmd = [java_executable]
        cmd.append(f"-Xmx{max_memory}M")
        cmd.append(f"-Xms{min_memory}M")
        cmd.extend(final_jvm_args)
        cmd.extend(["-cp", classpath])
        cmd.append(main_class)
        cmd.extend(mc_args)

        print("最终启动命令:")
        print(" ".join(cmd))

        # 设置环境变量（如有必要，例如用于原生库）
        env = os.environ.copy()
        natives_dir = str(self.mc_dir / "versions" / version_id / "natives")
        if platform.system() == "Windows":
            env["PATH"] = f"{natives_dir};{env['PATH']}"
        else:
            env["LD_LIBRARY_PATH"] = f"{natives_dir}:{env.get('LD_LIBRARY_PATH', '')}"

        print("正在启动游戏进程...")
        try:
            # 使用 Popen 来捕获输出
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1,
                cwd=str(self.get_instance_path()), # 在实例目录下运行
                env=env
            )
            # 此循环逐行读取游戏运行时的输出
            while True:
                output = process.stdout.readline()
                if output == '' and process.poll() is not None:
                    break
                if output:
                    print(output.strip(), flush=True) # 打印到控制台/日志

            rc = process.poll()
            print(f"游戏进程退出，代码: {rc}")

        except FileNotFoundError:
            print("错误: 未找到 Java 可执行文件。请确保已安装 Java 并将其添加到 PATH 环境变量中。")
        except Exception as e:
            print(f"启动游戏时发生错误: {e}")


class GameLogThread(QThread):
    """一个持续读取游戏进程输出的线程。"""
    log_signal = Signal(str)

    def __init__(self, process):
        super().__init__()
        self.process = process

    def run(self):
        while True:
            output = self.process.stdout.readline()
            if output == '' and self.process.poll() is not None:
                break
            if output:
                self.log_signal.emit(output.strip())
        self.log_signal.emit("--- 游戏进程结束 ---")


class InstanceManagerDialog(QDialog):
    """用于管理实例的对话框。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("管理实例")
        self.setGeometry(200, 200, 400, 300)
        self.layout = QVBoxLayout(self)

        self.list_widget = QListWidget()
        self.update_instance_list()
        self.layout.addWidget(self.list_widget)

        button_layout = QHBoxLayout()
        self.create_button = QPushButton("创建新实例")
        self.delete_button = QPushButton("删除所选")
        button_layout.addWidget(self.create_button)
        button_layout.addWidget(self.delete_button)
        self.layout.addLayout(button_layout)

        self.create_button.clicked.connect(self.create_instance)
        self.delete_button.clicked.connect(self.delete_instance)

    def update_instance_list(self):
        self.list_widget.clear()
        launcher = global_launcher_instance
        if launcher:
            instances_dir = launcher.instances_dir
            if instances_dir.exists():
                for item in instances_dir.iterdir():
                    if item.is_dir():
                        self.list_widget.addItem(item.name)

    def create_instance(self):
        name, ok = QInputDialog.getText(self, "创建实例", "输入实例名称:")
        if ok and name:
            launcher = global_launcher_instance
            if launcher:
                if launcher.create_instance(name):
                    self.update_instance_list()
                    QMessageBox.information(self, "成功", f"实例 '{name}' 已创建。")
                else:
                    QMessageBox.warning(self, "错误", f"创建实例 '{name}' 失败。它可能已存在。")

    def delete_instance(self):
        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "警告", "请选择一个实例以删除。")
            return

        item = selected_items[0]
        name = item.text()
        reply = QMessageBox.question(
            self, "确认删除",
            f"您确定要删除实例 '{name}' 吗？\n这将永久删除该实例的所有存档、配置和模组。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            launcher = global_launcher_instance
            if launcher:
                if launcher.delete_instance(name):
                    self.update_instance_list()
                    QMessageBox.information(self, "成功", f"实例 '{name}' 已删除。")
                    # 更新主窗口（如果有必要）
                    parent_window = self.parent()
                    if hasattr(parent_window, 'update_version_combo'):
                        parent_window.update_version_combo()


class ModManagerDialog(QDialog):
    """用于管理模组的对话框。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("管理模组")
        self.setGeometry(200, 200, 500, 400)
        self.layout = QVBoxLayout(self)

        self.mods_list_widget = QListWidget()
        self.update_mod_list()
        self.layout.addWidget(QLabel("已安装的模组:"))
        self.layout.addWidget(self.mods_list_widget)

        button_layout = QHBoxLayout()
        self.add_mod_button = QPushButton("添加模组...")
        self.remove_mod_button = QPushButton("移除所选")
        button_layout.addWidget(self.add_mod_button)
        button_layout.addWidget(self.remove_mod_button)
        self.layout.addLayout(button_layout)

        self.add_mod_button.clicked.connect(self.add_mod)
        self.remove_mod_button.clicked.connect(self.remove_mod)

    def update_mod_list(self):
        self.mods_list_widget.clear()
        launcher = global_launcher_instance
        if launcher:
            mods = launcher.get_installed_mods()
            for mod in mods:
                self.mods_list_widget.addItem(mod)

    def add_mod(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "选择模组文件", "", "模组文件 (*.jar);;所有文件 (*)")
        if file_path:
            launcher = global_launcher_instance
            if launcher:
                if launcher.add_mod(file_path):
                    self.update_mod_list()
                    QMessageBox.information(self, "成功", f"模组 '{Path(file_path).name}' 已添加。")
                else:
                    QMessageBox.warning(self, "错误", f"添加模组 '{Path(file_path).name}' 失败。")

    def remove_mod(self):
        selected_items = self.mods_list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "警告", "请选择一个模组以移除。")
            return

        item = selected_items[0]
        name = item.text()
        reply = QMessageBox.question(
            self, "确认移除",
            f"您确定要移除模组 '{name}' 吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            launcher = global_launcher_instance
            if launcher:
                if launcher.remove_mod(name):
                    self.update_mod_list()
                    QMessageBox.information(self, "成功", f"模组 '{name}' 已移除。")
                else:
                    QMessageBox.warning(self, "错误", f"移除模组 '{name}' 失败。")


class ResourceManagerDialog(QDialog):
    """用于管理资源包的对话框。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("管理资源包")
        self.setGeometry(200, 200, 500, 400)
        self.layout = QVBoxLayout(self)

        self.rps_list_widget = QListWidget()
        self.update_rp_list()
        self.layout.addWidget(QLabel("已安装的资源包:"))
        self.layout.addWidget(self.rps_list_widget)

        button_layout = QHBoxLayout()
        self.add_rp_button = QPushButton("添加资源包...")
        self.remove_rp_button = QPushButton("移除所选")
        button_layout.addWidget(self.add_rp_button)
        button_layout.addWidget(self.remove_rp_button)
        self.layout.addLayout(button_layout)

        self.add_rp_button.clicked.connect(self.add_resourcepack)
        self.remove_rp_button.clicked.connect(self.remove_resourcepack)

    def update_rp_list(self):
        self.rps_list_widget.clear()
        launcher = global_launcher_instance
        if launcher:
            rps = launcher.get_installed_resourcepacks()
            for rp in rps:
                self.rps_list_widget.addItem(rp)

    def add_resourcepack(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "选择资源包文件", "", "资源包文件 (*.zip *.jar);;所有文件 (*)")
        if file_path:
            launcher = global_launcher_instance
            if launcher:
                if launcher.add_resourcepack(file_path):
                    self.update_rp_list()
                    QMessageBox.information(self, "成功", f"资源包 '{Path(file_path).name}' 已添加。")
                else:
                    QMessageBox.warning(self, "错误", f"添加资源包 '{Path(file_path).name}' 失败。")

    def remove_resourcepack(self):
        selected_items = self.rps_list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "警告", "请选择一个资源包以移除。")
            return

        item = selected_items[0]
        name = item.text()
        reply = QMessageBox.question(
            self, "确认移除",
            f"您确定要移除资源包 '{name}' 吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            launcher = global_launcher_instance
            if launcher:
                if launcher.remove_resourcepack(name):
                    self.update_rp_list()
                    QMessageBox.information(self, "成功", f"资源包 '{name}' 已移除。")
                else:
                    QMessageBox.warning(self, "错误", f"移除资源包 '{name}' 失败。")


class OptionsManagerDialog(QDialog):
    """用于管理游戏选项的对话框。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("游戏选项")
        self.setGeometry(200, 200, 600, 500)
        self.layout = QVBoxLayout(self)

        # 为可能很长的选项列表设置滚动区域
        scroll_area = QScrollArea()
        scroll_widget = QWidget()
        self.scroll_layout = QVBoxLayout(scroll_widget)
        self.options_widgets = {} # 字典，用于保存选项部件以便保存

        self.load_options_ui()

        scroll_area.setWidget(scroll_widget)
        scroll_area.setWidgetResizable(True)
        self.layout.addWidget(scroll_area)

        self.save_button = QPushButton("保存选项")
        self.save_button.clicked.connect(self.save_options)
        self.layout.addWidget(self.save_button)

    def load_options_ui(self):
        launcher = global_launcher_instance
        if launcher:
            options_dict = launcher.read_options()
            # 示例：手动添加一些常见选项
            # 在实际场景中，您可以遍历字典并根据键创建适当的控件
            # 这里是一个关于几个已知键的简单示例

            # 渲染距离
            rd_layout = QHBoxLayout()
            rd_label = QLabel("渲染距离:")
            self.rd_spinbox = QSpinBox()
            self.rd_spinbox.setRange(2, 32)
            self.rd_spinbox.setValue(int(options_dict.get("renderDistance", 8)))
            rd_layout.addWidget(rd_label)
            rd_layout.addWidget(self.rd_spinbox)
            self.scroll_layout.addLayout(rd_layout)
            self.options_widgets["renderDistance"] = self.rd_spinbox

            # GUI 比例
            gs_layout = QHBoxLayout()
            gs_label = QLabel("GUI 比例:")
            self.gs_combobox = QComboBox()
            self.gs_combobox.addItems(["自动", "1", "2", "3", "4"]) # 常见值
            current_scale = options_dict.get("guiScale", "auto")
            # 将 "auto" 映射到 "自动"
            if current_scale == "auto":
                current_scale = "自动"
            index = self.gs_combobox.findText(current_scale)
            if index >= 0:
                self.gs_combobox.setCurrentIndex(index)
            gs_layout.addWidget(gs_label)
            gs_layout.addWidget(self.gs_combobox)
            self.scroll_layout.addLayout(gs_layout)
            self.options_widgets["guiScale"] = self.gs_combobox

            # 最大帧率
            mf_layout = QHBoxLayout()
            mf_label = QLabel("最大帧率:")
            self.mf_spinbox = QSpinBox()
            self.mf_spinbox.setRange(-1, 260) # -1 表示无限制
            self.mf_spinbox.setValue(int(options_dict.get("maxFps", 120)))
            mf_layout.addWidget(mf_label)
            mf_layout.addWidget(self.mf_spinbox)
            self.scroll_layout.addLayout(mf_layout)
            self.options_widgets["maxFps"] = self.mf_spinbox

            # 云 (布尔型)
            clouds_layout = QHBoxLayout()
            clouds_checkbox = QCheckBox("渲染云")
            clouds_checkbox.setChecked(options_dict.get("renderClouds", "true") == "true")
            clouds_layout.addWidget(clouds_checkbox)
            self.scroll_layout.addLayout(clouds_layout)
            self.options_widgets["renderClouds"] = clouds_checkbox

            # 根据需要添加更多选项...

    def save_options(self):
        launcher = global_launcher_instance
        if launcher:
            options_dict = launcher.read_options() # 读取当前状态以保留未管理的选项
            # 从UI更新值
            options_dict["renderDistance"] = str(self.options_widgets["renderDistance"].value())
            # 将 "自动" 映射回 "auto"
            gui_scale_val = self.options_widgets["guiScale"].currentText()
            if gui_scale_val == "自动":
                gui_scale_val = "auto"
            options_dict["guiScale"] = str(gui_scale_val)
            options_dict["maxFps"] = str(self.options_widgets["maxFps"].value())
            options_dict["renderClouds"] = "true" if self.options_widgets["renderClouds"].isChecked() else "false"
            # 写回
            launcher.write_options(options_dict)
            QMessageBox.information(self, "成功", "选项已成功保存。")


class LauncherWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        global global_launcher_instance
        self.launcher = MinecraftLauncherLogic()
        global_launcher_instance = self.launcher # 使启动器全局可访问

        self.setWindowTitle("增强型 Python Minecraft 启动器")
        self.setGeometry(100, 100, 800, 600)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)

        # 左侧面板: 主要控件
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_panel.setMaximumWidth(300) # 限制宽度以获得更好的布局

        # 身份验证分组
        auth_group = QGroupBox("身份验证")
        auth_layout = QVBoxLayout(auth_group)
        self.login_status_label = QLabel("状态: 未登录")
        self.login_button = QPushButton("使用微软账户登录")
        self.offline_login_button = QPushButton("离线登录")
        auth_layout.addWidget(self.login_status_label)
        auth_layout.addWidget(self.login_button)
        auth_layout.addWidget(self.offline_login_button)
        left_layout.addWidget(auth_group)

        # 实例管理分组
        instance_group = QGroupBox("实例管理")
        instance_layout = QVBoxLayout(instance_group)
        self.instance_label = QLabel(f"当前实例: {self.launcher.selected_instance}")
        self.manage_instances_button = QPushButton("管理实例...")
        self.select_instance_combo = QComboBox()
        self.refresh_instances()
        instance_layout.addWidget(self.instance_label)
        instance_layout.addWidget(self.select_instance_combo)
        instance_layout.addWidget(self.manage_instances_button)
        left_layout.addWidget(instance_group)

        # 版本与启动分组
        version_group = QGroupBox("版本与启动")
        version_layout = QVBoxLayout(version_group)
        self.version_label = QLabel("选择版本:")
        self.version_combo = QComboBox()
        self.refresh_versions()
        self.memory_label = QLabel("最大内存 (MB):")
        self.max_mem_spinbox = QSpinBox()
        self.max_mem_spinbox.setRange(1024, 32768)
        self.max_mem_spinbox.setValue(4096)
        self.jvm_args_label = QLabel("自定义 JVM 参数:")
        self.jvm_args_input = QLineEdit()
        self.launch_button = QPushButton("启动 Minecraft")
        version_layout.addWidget(self.version_label)
        version_layout.addWidget(self.version_combo)
        version_layout.addWidget(self.memory_label)
        version_layout.addWidget(self.max_mem_spinbox)
        version_layout.addWidget(self.jvm_args_label)
        version_layout.addWidget(self.jvm_args_input)
        version_layout.addWidget(self.launch_button)
        left_layout.addWidget(version_group)

        # 右侧面板: 模组/资源包/选项管理
        right_panel = QGroupBox("管理")
        right_layout = QVBoxLayout(right_panel)
        self.mods_button = QPushButton("管理模组")
        self.resourcepacks_button = QPushButton("管理资源包")
        self.options_button = QPushButton("编辑游戏选项")
        right_layout.addWidget(self.mods_button)
        right_layout.addWidget(self.resourcepacks_button)
        right_layout.addWidget(self.options_button)
        main_layout.addWidget(left_panel)
        main_layout.addWidget(right_panel)

        # 底部面板: 日志输出
        bottom_panel = QGroupBox("日志输出")
        bottom_layout = QVBoxLayout(bottom_panel)
        self.log_output = QTextEdit()
        self.log_output.setReadOnly(True)
        font = QFont("Courier New", 8) # 用于日志的等宽字体
        self.log_output.setFont(font)
        bottom_layout.addWidget(self.log_output)
        main_layout.addWidget(bottom_panel)

        # 连接信号
        self.login_button.clicked.connect(self.login)
        self.offline_login_button.clicked.connect(self.login_offline)
        self.manage_instances_button.clicked.connect(self.open_instance_manager)
        self.select_instance_combo.currentTextChanged.connect(self.on_instance_changed)
        self.launch_button.clicked.connect(self.launch)
        self.mods_button.clicked.connect(self.open_mod_manager)
        self.resourcepacks_button.clicked.connect(self.open_resourcepack_manager)
        self.options_button.clicked.connect(self.open_options_manager)

        # 将打印语句重定向到日志
        class EmittingStream:
            def __init__(self, text_widget):
                self.text_widget = text_widget

            def write(self, text):
                self.text_widget.moveCursor(self.text_widget.textCursor().End)
                self.text_widget.insertPlainText(text + '\n')
                QApplication.processEvents() # 允许 UI 更新

            def flush(self):
                pass

        sys.stdout = EmittingStream(self.log_output)
        sys.stderr = EmittingStream(self.log_output)

    def refresh_instances(self):
        self.select_instance_combo.clear()
        instances_dir = self.launcher.instances_dir
        if instances_dir.exists():
            for item in instances_dir.iterdir():
                if item.is_dir():
                    self.select_instance_combo.addItem(item.name)
        # 设置当前选中的实例
        current_index = self.select_instance_combo.findText(self.launcher.selected_instance)
        if current_index >= 0:
            self.select_instance_combo.setCurrentIndex(current_index)

    def refresh_versions(self):
        self.version_combo.clear()
        try:
            versions = self.launcher.get_available_versions()
            self.version_combo.addItems(versions)
        except Exception as e:
            print(f"加载版本时出错: {e}")
            self.version_combo.addItem("加载版本时出错")

    def on_instance_changed(self, name):
        if name: # 确保名称不为空
            self.launcher.selected_instance = name
            self.instance_label.setText(f"当前实例: {name}")
            self.launcher.save_settings()
            print(f"已切换到实例: {name}")

    def login(self):
        success = self.launcher.authenticate_microsoft()
        if success:
            self.login_status_label.setText(f"状态: 已作为 {self.launcher.profile['name']} 登录")
            self.refresh_versions() # 登录后刷新，可能有新的版本下载
            print(f"已作为 {self.launcher.profile['name']} 登录")
        else:
            QMessageBox.critical(self, "登录失败", "无法登录。请检查控制台输出。")

    def login_offline(self):
        username, ok = QInputDialog.getText(self, "离线登录", "输入用户名:")
        if ok:
            success = self.launcher.authenticate_offline(username)
            if success:
                self.login_status_label.setText(f"状态: 离线模式，用户名 {self.launcher.profile['name']}")
                print(f"离线登录，用户名 {username}")
            else:
                QMessageBox.critical(self, "登录失败", "离线登录失败。请检查控制台输出。")

    def launch(self):
        version = self.version_combo.currentText()
        if not version:
            QMessageBox.warning(self, "无版本", "请选择一个要启动的版本。")
            return

        max_mem = self.max_mem_spinbox.value()
        custom_jvm_args = self.jvm_args_input.text()

        # 在单独的线程中运行启动，以防止 UI 冻结
        launch_thread = LaunchThread(self.launcher, version, max_mem, custom_jvm_args)
        launch_thread.start()

    def open_instance_manager(self):
        dialog = InstanceManagerDialog(self)
        dialog.exec()
        self.refresh_instances() # 对话框关闭后刷新

    def open_mod_manager(self):
        dialog = ModManagerDialog(self)
        dialog.exec()
        # 无需刷新，模组管理器自行处理其列表

    def open_resourcepack_manager(self):
        dialog = ResourceManagerDialog(self)
        dialog.exec()
        # 无需刷新，资源包管理器自行处理其列表

    def open_options_manager(self):
        dialog = OptionsManagerDialog(self)
        dialog.exec()


class LaunchThread(QThread):
    def __init__(self, launcher, version, max_memory, custom_jvm_args):
        super().__init__()
        self.launcher = launcher
        self.version = version
        self.max_memory = max_memory
        self.custom_jvm_args = custom_jvm_args

    def run(self):
        self.launcher.launch_game(self.version, max_memory=self.max_memory, custom_jvm_args=self.custom_jvm_args)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = LauncherWindow()
    window.show()
    sys.exit(app.exec())